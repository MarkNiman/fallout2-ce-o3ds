"""PC peer for the Old 3DS benchmark. Example: py -3 network.py 192.168.1.37"""
import argparse
import csv
import ipaddress
import secrets
import select
import socket
import struct
import sys
import time

MAGIC, READY, PACKET = 0x4F334231, 0x52454144, 1200
clock = time.perf_counter


def exact(sock, size, deadline):
    buf = bytearray()
    while len(buf) < size:
        left = deadline - clock()
        if left <= 0:
            raise TimeoutError("phase deadline")
        sock.settimeout(left)
        data = sock.recv(min(size - len(buf), 65536))
        if not data:
            raise ConnectionError("3DS closed the connection")
        buf.extend(data)
    return buf


def read(tcp, timeout=10):
    return struct.unpack("!I", exact(tcp, 4, clock() + timeout))[0]


def send(tcp, *values):
    tcp.settimeout(10)
    tcp.sendall(struct.pack("!" + "I" * len(values), *values))


def expect_ready(tcp):
    if read(tcp) != READY:
        raise ValueError("invalid phase marker")


def duration(start):
    return max(1, round((clock() - start) * 1e6))


def send_udp(udp, cookie, packets):
    start = clock()
    for seq in range(packets):
        delay = start + seq / 1000 - clock()
        if delay > 0:
            time.sleep(delay)
        if clock() - start > 20:
            raise TimeoutError("UDP send timeout")
        data = struct.pack("!II", cookie, seq) + bytes(PACKET - 8)
        if udp.send(data) != PACKET:
            raise IOError("short UDP send")
    return duration(start)


def receive_udp(tcp, udp, cookie, packets):
    seen = set()
    start = last = clock()
    end, sent_us = start + 25, None
    send(tcp, READY)
    while clock() < end:
        readers = [udp, tcp] if sent_us is None else [udp]
        ready = select.select(readers, [], [], max(0, end - clock()))[0]
        if udp in ready:
            data = udp.recv(65535)
            if len(data) == PACKET:
                tag, seq = struct.unpack_from("!II", data)
                if tag == cookie and seq < packets and seq not in seen:
                    seen.add(seq)
                    last = clock()
        if tcp in ready:
            sent_us = read(tcp, 5)
            last = clock()
            end = last + 0.35
        if sent_us and len(seen) == packets:
            break
    if not sent_us:
        raise TimeoutError("UDP finish message missing")
    return len(seen), max(1, round((last - start) * 1e6)), sent_us


def _transfer(tcp, udp, cookie):
    result = {}

    def report(key, value, unit="B/s"):
        print(f"{key:14} {value:12.2f} {unit}", flush=True)
        result[key] = value

    def udp_result(key, count, recv_us, sent_us):
        if count > packets or not 0 < recv_us <= 30000000 or not 0 < sent_us <= 30000000:
            raise ValueError("invalid UDP report")
        report(key, count * (PACKET - 8) * 1e6 / recv_us)
        report(key + "_loss", 100.0 * (packets - count) / packets, "%")
        report(key + "_offer", packets * (PACKET - 8) * 1e6 / sent_us)

    size, packets = read(tcp), read(tcp)
    if (size, packets) not in ((4 * 1024**2, 3072), (256 * 1024, 160)):
        raise ValueError("unexpected test sizes")

    print("rx = PC -> 3DS, tx = 3DS -> PC", flush=True)
    tcp.settimeout(60)
    tcp.sendall(bytes(size))
    us = read(tcp, 65)
    if not 0 < us <= 70000000:
        raise ValueError("invalid TCP report")
    report("tcp_rx", size * 1e6 / us)
    start = clock()
    send(tcp, READY)
    exact(tcp, size, start + 65)
    us = duration(start)
    send(tcp, us)
    report("tcp_tx", size * 1e6 / us)

    expect_ready(tcp)
    sent_us = send_udp(udp, cookie, packets)
    send(tcp, sent_us)
    count, us = read(tcp), read(tcp)
    udp_result("udp_rx", count, us, sent_us)
    if not count:
        raise ConnectionError("no UDP received by 3DS")
    count, us, sent_us = receive_udp(tcp, udp, cookie, packets)
    send(tcp, count, us)
    udp_result("udp_tx", count, us, sent_us)
    expect_ready(tcp)
    return result


def measure(address, port=34567):
    cookie = secrets.randbits(32)
    with socket.create_connection((address, port), timeout=5) as tcp, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.settimeout(5)
        udp.bind(tcp.getsockname())
        udp.connect(tcp.getpeername())
        send(tcp, MAGIC, cookie)
        return _transfer(tcp, udp, cookie)


def run_reference(tcp, udp, baseline, out, build, cookies, stamp):
    """v0.1 bidirectional checks inside one v0.2 session."""
    path = out / ("reference-" + stamp + ".csv")
    print("TCP + UDP baseline:", path.resolve(), flush=True)
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        for index in range(1, baseline + 1):
            cookie = secrets.randbits(32)
            while not cookie or cookie in cookies:
                cookie = secrets.randbits(32)
            cookies.add(cookie)
            print(f"Reference {index}/{baseline}", flush=True)
            send(tcp, cookie, 0, PACKET, 1, 0, 0, 1000)
            row = dict(build=build, run=index, **_transfer(tcp, udp, cookie))
            if index == 1:
                writer = csv.DictWriter(f, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
            f.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address", type=ipaddress.IPv4Address, help="console LAN IPv4")
    args = parser.parse_args()
    try:
        measure(str(args.address))
    except (OSError, ValueError) as error:
        sys.exit(f"Network benchmark failed: {error}")

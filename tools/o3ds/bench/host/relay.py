"""Optional one-console HTTP/HTTPS forward proxy for 3hs. Python 3.9+, trusted LAN only."""
import argparse
from collections import deque
import ipaddress
from itertools import count
import re
import select
import signal
import socket
import socketserver
import sys
import threading
import time

PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
CHUNK = 65536
DOWN_BUFFER = 4 * 1024 * 1024
MAX_HEADER = 65536
MAX_BODY = 1024 * 1024
IDLE = 90
STREAM_IDS = count(1)
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*erista\.me")
FIELD = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
HOP = {b'connection', b'proxy-connection', b'keep-alive', b'proxy-authorization',
       b'proxy-authenticate', b'te', b'trailer', b'upgrade', b'host'}


class Refused(Exception):
    pass


def authority(value, port):
    name, sep, number = value.decode('ascii').lower().partition(':')
    if len(name) > 253 or not HOST.fullmatch(name) or (sep and number != str(port)):
        raise Refused()
    return name


def read_request(client):
    raw = bytearray()
    deadline = time.monotonic() + 15
    while b'\r\n\r\n' not in raw:
        if len(raw) >= MAX_HEADER or time.monotonic() > deadline:
            raise ValueError()
        data = client.recv(min(8192, MAX_HEADER - len(raw)))
        if not data:
            raise ValueError()
        raw.extend(data)
    head, tail = bytes(raw).split(b'\r\n\r\n', 1)
    lines = head.split(b'\r\n')
    method, target, version = lines[0].split(b' ')
    if (version not in (b'HTTP/1.0', b'HTTP/1.1') or not target
            or any(c <= 32 or c >= 127 for c in target) or b'\\' in target or b'#' in target):
        raise ValueError()
    headers = []
    values = {}
    for line in lines[1:]:
        key, colon, val = line.partition(b':')
        if not colon or not FIELD.fullmatch(key) or re.search(rb'[\x00-\x08\x0a-\x1f\x7f]', val):
            raise ValueError()
        field = key.lower()
        if field in (b'transfer-encoding', b'upgrade', b'expect'):
            raise ValueError()
        if field in values and field in (b'host', b'content-length', b'connection'):
            raise ValueError()
        values[field] = val.strip()
        headers.append((key, val))
    length = values.get(b'content-length', b'0')
    if not length.isdigit() or len(length) > 8 or int(length) > MAX_BODY:
        raise ValueError()
    length = int(length)
    if method == b'CONNECT':
        if not target.endswith(b':443') or length:
            raise Refused()
        host = authority(target, 443)
        if b'host' in values and authority(values[b'host'], 443) != host:
            raise Refused()
        return host, 443, tail
    if method not in (b'GET', b'HEAD', b'POST'):
        raise Refused()
    if target[:7].lower() == b'http://':
        match = re.fullmatch(rb'([^/?]+)(.*)', target[7:])
        if not match:
            raise ValueError()
        site, path = match.groups()
        host = authority(site, 80)
        if not path.startswith(b'/'):
            path = b'/' + path
        if b'host' in values and authority(values[b'host'], 80) != host:
            raise Refused()
    elif target.startswith(b'/') and b'host' in values:
        host = authority(values[b'host'], 80)
        path = target
    else:
        raise ValueError()
    if (method != b'POST' and length) or len(tail) > length:
        raise ValueError()
    drop = HOP | {f.strip().lower() for f in values.get(b'connection', b'').split(b',')}
    if b'content-length' in drop:
        raise ValueError()
    out = [method + b' ' + path + b' ' + version, b'Host: ' + host.encode('ascii')]
    out += [key + b':' + val for key, val in headers if key.lower() not in drop]
    out += [b'Connection: close', b'', b'']
    body = bytearray(tail)
    while len(body) < length:
        data = client.recv(min(CHUNK, length - len(body)))
        if not data or time.monotonic() > deadline:
            raise ValueError()
        body.extend(data)
    return host, 80, b'\r\n'.join(out) + body


def connect_upstream(host, port):
    # Resolve once, then connect to that exact public IPv4 address.
    for af, kind, proto, _, addr in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        ip = ipaddress.IPv4Address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            continue
        sock = socket.socket(af, kind, proto)
        try:
            sock.settimeout(10)
            sock.connect(addr)
            return sock
        except OSError:
            sock.close()
    raise OSError("no upstream")


def transfer(client, server, tunnel, stream=0):
    # Buffers are indexed by destination. Limit read-ahead even if the SD stalls.
    for sock in (client, server):
        sock.setblocking(False)
    to = {server: client, client: server}
    pending = {client: deque(), server: deque()}
    queued = {client: 0, server: 0}
    limit = {client: DOWN_BUFFER, server: 4 * CHUNK}
    sources = {server, client} if tunnel else {server}
    sent = previous = 0
    started = tick = last_io = time.monotonic()
    while server in sources or pending[client]:
        readers = [sock for sock in sources
                   if queued[to[sock]] < limit[to[sock]] and len(pending[to[sock]]) < 512]
        writers = [sock for sock, queue in pending.items() if queue]
        readable, writable, _ = select.select(readers, writers, [], 1.0)
        now = time.monotonic()
        if now - last_io > IDLE:
            raise TimeoutError()
        for sock in readable:
            dst = to[sock]
            try:
                data = sock.recv(min(CHUNK, limit[dst] - queued[dst]))
            except BlockingIOError:
                continue
            if not data:
                sources.remove(sock)
                if sock is client and not pending[server]:
                    server.shutdown(socket.SHUT_WR)
                continue
            pending[dst].append(memoryview(data))
            queued[dst] += len(data)
            last_io = now
        for sock in writable:
            queue = pending[sock]
            try:
                count = sock.send(queue[0])
            except BlockingIOError:
                continue
            if not count:
                raise ConnectionError()
            queued[sock] -= count
            last_io = now
            if sock is client:
                sent += count
            if count == len(queue[0]):
                queue.popleft()
                if sock is server and not queue and client not in sources:
                    server.shutdown(socket.SHUT_WR)
            else:
                queue[0] = queue[0][count:]
        if now - tick >= 5:
            elapsed = now - tick
            speed = (sent - previous) / elapsed / 1024
            print(f"[{stream}] PC -> 3DS: {sent / 1048576:.2f} MiB, "
                  f"last {elapsed:.1f}s {speed:.1f} KiB/s, "
                  f"avg {sent / (now-started) / 1024:.0f} KiB/s, "
                  f"queued {queued[client] / 1024:.0f} KiB", flush=True)
            previous = sent
            tick = now
    return sent


def reject(client, code):
    try:
        client.sendall(b'HTTP/1.1 ' + code + b'\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
    except OSError:
        pass


def serve_client(client, addr, console_ip):
    if addr[0] != console_ip:
        return
    client.settimeout(12)
    try:
        host, port, initial = read_request(client)
    except Refused:
        print("Blocked destination or method. Only erista.me HTTP/HTTPS is allowed.", flush=True)
        return reject(client, b'403 Forbidden')
    except (ValueError, OSError):
        return reject(client, b'400 Bad Request')
    try:
        upstream = connect_upstream(host, port)
    except OSError:
        print("Origin connection failed. Check DNS and Internet on PC.", flush=True)
        return reject(client, b'502 Bad Gateway')
    with upstream:
        stream = next(STREAM_IDS)
        print(f"[{stream}] 3DS connected via", "HTTPS tunnel" if port == 443 else "HTTP", flush=True)
        try:
            upstream.settimeout(15)
            if port == 443:
                client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            if initial:
                upstream.sendall(initial)
            sent = transfer(client, upstream, port == 443, stream)
            print(f"[{stream}] Closed. Sent {sent / 1024:.1f} KiB to 3DS socket.", flush=True)
        except OSError:
            print(f"[{stream}] Stream interrupted or idle.", flush=True)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            serve_client(self.request, self.client_address, self.server.console_ip)
        except OSError:
            print("Connection interrupted.", flush=True)


class Relay(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True

    def __init__(self, address, console_ip):
        self.console_ip = console_ip
        self.slots = threading.BoundedSemaphore(6)
        super().__init__(address, Handler)

    def verify_request(self, request, client_address):
        return client_address[0] == self.console_ip

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        print("Request failed.", flush=True)


def lan_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in network for network in PRIVATE):
        raise ValueError("Use a private IPv4 address.")
    return str(ip)


def local_address(console_ip):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect((console_ip, 34567))
        host = lan_ip(route.getsockname()[0])
    if host == console_ip:
        raise ValueError("Enter the console's IP, not the PC's IP.")
    return host


def stop_key():
    if sys.platform == "win32":
        import msvcrt
        if not msvcrt.kbhit():
            return False
        key = msvcrt.getwch()
        if key in ("\x00", "\xe0"):
            msvcrt.getwch()  # discard the scan code of a special key
            return False
        return key.lower() in ("q", "й")
    if not select.select([sys.stdin], [], [], 0)[0]:
        return False
    line = sys.stdin.readline()
    return not line or line.strip().lower() in ("q", "й")


class Guard:
    """Only intercept SIGINT in interactive, opt-in mode. Log outside the handler."""

    def __init__(self):
        self.count = self.reported = 0
        self.started = time.monotonic()
        self.log_ok = True

    def on_interrupt(self, signum, frame):
        self.count += 1

    def event(self, text):
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"{timestamp} +{time.monotonic() - self.started:.1f}s {text}"
        if self.log_ok:
            try:
                with open("relay-events.log", "a", encoding="utf-8") as log:
                    print(line, file=log)
            except OSError:
                self.log_ok = False
                print("Cannot write relay-events.log. Console output only.", flush=True)
        print(line, flush=True)

    def serve(self, server):
        server.timeout = 0.25
        self.event(f"LISTENING on port {server.server_address[1]} (guard). Press Q to stop."
                   + ("" if sys.platform == "win32" else " Confirm with Enter."))
        next_check = time.monotonic() + 5
        while True:
            if self.count != self.reported:
                self.reported = self.count
                self.event(f"SIGINT received (total {self.reported}). Still running. Q to stop.")
            if stop_key():
                self.event("Stopped by Q or terminal EOF. Restore the original 3hs proxy.")
                return
            server.handle_request()
            now = time.monotonic()
            if now >= next_check:
                print(f"LISTENING | uptime {int(now - self.started)} s | SIGINT {self.count}",
                      flush=True)
                next_check = now + 30


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("console", help="3DS private IPv4 address, e.g. 192.168.50.22")
    parser.add_argument("--port", type=int, default=8088, help="PC listening port (default: 8088)")
    parser.add_argument("--guard", action="store_true",
                        help="interactive mode: log SIGINT and keep listening. Q to stop.")
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("Use a port between 1024 and 65535.")
    if args.guard and not (sys.stdin and sys.stdin.isatty()):
        parser.error("--guard needs an interactive terminal. Run in a normal PowerShell window.")
    guard = Guard() if args.guard else None
    if guard:
        previous = signal.signal(signal.SIGINT, guard.on_interrupt)
    try:
        if guard:
            guard.event(f"Starting guard on {sys.platform}, Python {sys.version.split()[0]}")
        console = lan_ip(args.console)
        host = local_address(console)
        with Relay((host, args.port), console) as server:
            print(f"3hs custom proxy for {console} only. Use a trusted home network.")
            print(f"Host: {host}    Port: {args.port}")
            print("Leave user/password empty. Keep this window open.")
            if guard:
                guard.serve(server)
            else:
                print("Restore the old proxy setting in 3hs before pressing Ctrl+C here.", flush=True)
                server.serve_forever(poll_interval=0.25)
    except ValueError as error:
        if guard:
            guard.event("Stopped: invalid network configuration or input.")
        parser.error(str(error))
    except OSError as error:
        if guard:
            guard.event(f"Stopped: {type(error).__name__}, errno={error.errno}, "
                        f"winerror={getattr(error, 'winerror', None)}")
        print(f"Relay error ({error}). Check the PC's LAN route and port.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        if guard:
            guard.event(f"Stopped: KeyboardInterrupt. Recorded SIGINT count: {guard.count}.")
            return 130
        print("Stopped (KeyboardInterrupt). Restore the original proxy setting in 3hs.")
    except Exception as error:
        if guard:
            guard.event(f"Stopped: {type(error).__name__}. See console for details.")
        raise
    finally:
        if guard:
            signal.signal(signal.SIGINT, previous)
    return 0


if __name__ == "__main__":
    sys.exit(main())

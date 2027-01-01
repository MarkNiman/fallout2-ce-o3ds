"""Old 3DS Lab 0.2. Run the PC-to-3DS UDP series over one LAN session."""
import argparse
import csv
import datetime
import ipaddress
import re
import secrets
import socket
import struct
import sys
import time
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import NamedTuple


MAGIC, READY, SKIP, DONE = 0x4F334232, 0x52454144, 0x534B4950, 0x444F4E45
COMMAND = struct.Struct("!7I")
REPORT = struct.Struct("!16I")
WORD = struct.Struct("!I")
HEADER = struct.Struct("!II")
LAN = tuple(map(ipaddress.IPv4Network, ("192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8")))
REPORT_FIELDS = (
    "received", "elapsed_us", "poll_calls", "poll_us", "recv_calls", "recv_us",
    "duplicates", "reordered", "invalid", "loss_runs", "longest_loss", "max_batch",
    "max_gap_us", "sent_us", "buf_status", "actual_buf_bytes",
)
DERIVED = (
    "loss_pct", "offer_Bps", "goodput_Bps", "offered_pps", "poll_avg_us", "recv_avg_us",
    "pc_short_pct", "pc_max_gap_ms",
)
FIELDS = (
    "build", "trial", "phase", "repeat", "status", "target_pps", "size", "packets",
    "batch", "threaded", "request_buf_bytes",
) + REPORT_FIELDS + DERIVED


class Case(NamedTuple):
    pps: int
    size: int = 1200
    batch: int = 32
    threaded: int = 0
    buffer: int = 0


def matrix():
    # Compare one factor at a time. Each A/B pair remains adjacent even
    # when the complete order reverses on the following repetition.
    sizes = (256, 512, 1024, 1400)
    tests = [Case(rate, batch=b) for rate in (200, 300, 500, 1000) for b in (1, 32)]
    tests += [Case(500, size, b) for size in sizes for b in (1, 32)]
    # Repeat the size sweep at roughly the payload offered by 1200B @ 200pps.
    tests += [Case(round(238400 / (s - HEADER.size)), s) for s in sizes]
    tests += [Case(500, buffer=n) for n in (32768, 131072)]
    tests += [Case(rate, threaded=1) for rate in (500, 1000)]
    return tests


def read_exact(sock, n):
    # One deadline for the entire reply, including any partial reads.
    data = bytearray()
    deadline = time.perf_counter() + 10
    while len(data) < n:
        left = deadline - time.perf_counter()
        if left <= 0:
            raise TimeoutError("3DS reply timeout")
        sock.settimeout(left)
        block = sock.recv(n - len(data))
        if not block:
            raise ConnectionError("3DS disconnected or cancelled the series")
        data.extend(block)
    sock.settimeout(10)
    return bytes(data)


def marker(sock):
    return WORD.unpack(read_exact(sock, WORD.size))[0]


def handshake(tcp):
    tcp.sendall(WORD.pack(MAGIC))
    if marker(tcp) != MAGIC:
        raise ValueError("select the v0.2 automated UDP mode on the 3DS")
    build = read_exact(tcp, 40).rstrip(b"\0").decode("ascii")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._+-]*", build):
        raise ValueError("invalid build name")
    return build


def send_udp(udp, cookie, case, packets):
    payload = bytes(case.size - HEADER.size)
    clock = time.perf_counter
    stamps = []
    start = clock()
    for seq in range(packets):
        # Absolute targets prevent the time spent in send() from accumulating.
        delay = start + seq / case.pps - clock()
        if delay > 0:
            time.sleep(delay)
        if clock() - start > 18:
            raise TimeoutError("UDP sender stalled")
        if udp.send(HEADER.pack(cookie, seq) + payload) != case.size:
            raise OSError("short datagram")
        stamps.append(clock())
    elapsed = max(1, round((stamps[-1] - start) * 1e6))
    return elapsed, stamps


def decode(raw, case, packets, sent_us, stamps):
    r = dict(zip(REPORT_FIELDS, REPORT.unpack(raw)))
    n = r["received"]
    elapsed = r["elapsed_us"]
    missing = packets - n
    if (n > packets or not 0 < elapsed <= 21_000_000 or r["sent_us"] != sent_us
            or r["buf_status"] not in ((1, 2) if case.buffer else (0,))
            or r["reordered"] > n or r["max_batch"] > case.batch
            or r["loss_runs"] > missing or r["longest_loss"] > missing
            or bool(r["loss_runs"]) != bool(missing) or bool(r["longest_loss"]) != bool(missing)):
        raise ValueError("inconsistent statistics from 3DS")
    status = "ok"
    if r["buf_status"] == 2:
        status = "buffer_rejected"
    elif case.buffer and not r["actual_buf_bytes"]:
        status = "buffer_unverified"
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    scale = (case.size - HEADER.size) * 1e6
    r.update(status=status, loss_pct=missing * 100 / packets,
             offer_Bps=packets * scale / sent_us, goodput_Bps=n * scale / elapsed,
             offered_pps=packets * 1e6 / sent_us,
             pc_short_pct=100 * sum(g < 0.25 / case.pps for g in gaps) / len(gaps),
             pc_max_gap_ms=max(gaps) * 1000)
    for op in ("poll", "recv"):
        calls = r[op + "_calls"]
        r[op + "_avg_us"] = r[op + "_us"] / calls if calls else None
    return r


def measure(tcp, udp, cookie, case, packets):
    tcp.sendall(COMMAND.pack(cookie, packets, case.size, case.batch, case.threaded,
                             case.buffer, case.pps))
    response = marker(tcp)
    if response == SKIP and case.threaded:
        return {"status": "thread_unavailable"}
    if response != READY:
        raise ValueError("unexpected trial acknowledgement")
    sent_us, stamps = send_udp(udp, cookie, case, packets)
    tcp.sendall(WORD.pack(sent_us))
    return decode(read_exact(tcp, REPORT.size), case, packets, sent_us, stamps)


def usable(row):
    # Do not recommend a target the PC failed to sustain.
    return row["status"] == "ok" and abs(row["offered_pps"] / row["target_pps"] - 1) <= 0.05


def search(baseline, batch, loss, quick, trial):
    """Probe between observed rates, then re-test the highest passing candidate."""
    levels = defaultdict(list)
    for r in baseline:
        if (r["phase"] == "matrix" and r["size"] == 1200 and r["batch"] == batch
                and not r["threaded"] and not r["request_buf_bytes"] and usable(r)):
            levels[r["target_pps"]].append(r["loss_pct"])
    passing = {p for p, values in levels.items() if median(values) <= loss}
    initial = passing.copy()
    tested = set(levels)
    for i in range(1 if quick else 4):
        low = max(passing, default=0)
        high = min((p for p in tested if p > low), default=1225)
        if low == 1200 or high == 100 or high - low <= 25:
            break
        if not low:
            rate = 100
        elif high > 1200:
            rate = 1200
        else:
            rate = ((high + low) // 50) * 25
        test = trial(Case(rate, batch=batch), "refine", i + 1)
        tested.add(rate)
        if usable(test) and test["loss_pct"] <= loss:
            passing.add(rate)
    if not passing:
        return None
    best = max(passing)
    # If a single refinement was optimistic, prefer a repeat-tested fallback.
    lower = (initial - {best}) or (passing - {best})
    for i, rate in enumerate([best] + ([max(lower)] if lower else [])):
        result = trial(Case(rate, batch=batch), "confirm", i + 1)
        if usable(result) and result["loss_pct"] <= loss:
            return result
    return None


def comparisons(rows):
    """Same trial pass, rate, datagram size, buffer and main thread only."""
    pairs = defaultdict(dict)
    for r in rows:
        if (r["phase"] in ("matrix", "custom") and not r["threaded"] and not r["request_buf_bytes"]
                and usable(r)):
            # Adjacent rows form a pair, even if a custom sweep repeats a rate.
            key = r["size"], r["target_pps"], (r["trial"] - 1) // 2, r["actual_buf_bytes"]
            pairs[key][r["batch"]] = r
    groups = defaultdict(list)
    for (size, rate, _, actual), pair in pairs.items():
        if 1 in pair and 32 in pair:
            groups[size, rate, actual].append((pair[1], pair[32]))
    for (size, rate, actual), pairs in sorted(groups.items()):
        yield {
            "size": size, "target_pps": rate, "actual_buf_bytes": actual, "pairs": len(pairs),
            "single_Bps": median(a["goodput_Bps"] for a, b in pairs),
            "batch_Bps": median(b["goodput_Bps"] for a, b in pairs),
            "paired_delta_Bps": median(b["goodput_Bps"] - a["goodput_Bps"] for a, b in pairs),
            "paired_delta_loss_pp": median(b["loss_pct"] - a["loss_pct"] for a, b in pairs),
        }


def summarize(rows, recommendations, loss):
    print("\nA/B по парным замерам. Скорость в КиБ/с, изменение потерь в п.п.")
    print("  bytes   pps pairs   single    batch    delta    loss delta")
    for d in comparisons(rows):
        print(f"{d['size']:7d} {d['target_pps']:5d} {d['pairs']:5d} "
              f"{d['single_Bps']/1024:8.1f} {d['batch_Bps']/1024:8.1f} "
              f"{d['paired_delta_Bps']/1024:+8.1f} {d['paired_delta_loss_pp']:+12.2f}")
    if recommendations:
        print(f"Подтверждённый режим для 1200 байт при потерях до {loss:g}%")
    for batch, row in recommendations.items():
        info = (f"{row['target_pps']} пак/с, {row['goodput_Bps']/1024:.1f} КиБ/с, "
                f"потери {row['loss_pct']:.2f}%" if row else "нет подтверждения")
        print(f"batch={batch:2d}  {info}")
    if any(not usable(r) for r in rows):
        print("Проверь status и offered_pps в CSV. Часть строк исключена из сравнения.")


def run(address, port=34567, quick=False, repeats=None, loss=1.0, out=Path("."),
        baseline=0, pps=None):
    ip = ipaddress.IPv4Address(address)
    if not ip.is_loopback and not any(ip in net for net in LAN):
        raise ValueError("expected a private LAN address")
    if pps is not None and (not 1 <= len(pps) <= 24 or not all(100 <= n <= 1200 for n in pps)):
        raise ValueError("use 1..24 target rates in 100..1200 pps")
    if repeats is None:
        repeats = 1 if quick or pps else 3
    if not 1 <= repeats <= 8 or not 1 <= port <= 65535 or not 0 <= loss < 100:
        raise ValueError("repeats 1..8, port 1..65535, loss in [0, 100)")
    cases = [Case(rate, batch=b) for rate in pps for b in (1, 32)] if pps else matrix()
    max_trials = len(cases) * repeats + (0 if pps else 6 if quick else 12)
    if not 0 <= baseline <= 6 or max_trials + baseline > 240:
        raise ValueError("baseline 0..6 and at most 240 total trials")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = out / ("suite-" + stamp + ".csv")
    rows, cookies = [], set()
    with socket.create_connection((str(ip), port), timeout=6) as tcp, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.settimeout(10)
        udp.settimeout(2)
        udp.bind(tcp.getsockname())
        udp.connect(tcp.getpeername())
        build = handshake(tcp)
        if baseline:
            from network import run_reference
            run_reference(tcp, udp, baseline, out, build, cookies, stamp)
            tcp.settimeout(10)
            udp.settimeout(2)
        print(f"Old 3DS Lab 0.2  {build}  |  CSV  {path.resolve()}", flush=True)
        with path.open("x", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()

            def trial(case, phase, repeat):
                cookie = secrets.randbits(32)
                while not cookie or cookie in cookies:
                    cookie = secrets.randbits(32)
                cookies.add(cookie)
                packets = round(case.pps * (0.25 if quick else 2.0))
                stats = measure(tcp, udp, cookie, case, packets)
                row = dict(build=build, trial=len(rows) + 1, phase=phase, repeat=repeat,
                           target_pps=case.pps, size=case.size, packets=packets,
                           batch=case.batch, threaded=case.threaded,
                           request_buf_bytes=case.buffer, **stats)
                writer.writerow(row)
                f.flush()
                rows.append(row)
                info = row["status"]
                if "received" in row:
                    info += f"  {row['goodput_Bps']/1024:7.1f} KiB/s  loss {row['loss_pct']:6.2f}%"
                print(f"[{len(rows):3}/{max_trials} max] {phase:7} {case.size:4}B {case.pps:4}pps "
                      f"batch={case.batch:2} thread={case.threaded} buf={case.buffer:6}  {info}", flush=True)
                return row

            for rep in range(1, repeats + 1):
                order = cases
                if rep % 2 == 0:
                    order = ([Case(rate, batch=b) for rate in pps for b in (32, 1)]
                             if pps else reversed(cases))
                for case in order:
                    trial(case, "custom" if pps else "matrix", rep)
            recommendations = {} if pps else {
                b: search(rows, b, loss, quick, trial) for b in (1, 32)
            }
            tcp.sendall(COMMAND.pack(*([0] * 7)))
            if marker(tcp) != DONE:
                raise ValueError("series not acknowledged by 3DS")
    summarize(rows, recommendations, loss)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address", help="3DS LAN IPv4 shown in the automated UDP mode")
    parser.add_argument("--port", type=int, default=34567)
    parser.add_argument("--quick", action="store_true", help="short smoke test, 0.25 s per case")
    parser.add_argument("--repeats", type=int, help="passes, 1..8 (default 3 or 1 for quick/custom)")
    parser.add_argument("--baseline", type=int, help="0..6 reference runs (default 1 or 0 for quick/custom)")
    parser.add_argument("--pps", nargs="+", type=int, help="custom ordered 1200B A/B sweep, 1..24 rates in 100..1200, no adaptive search")
    parser.add_argument("--loss", type=float, default=1.0, help="maximum loss in percent (default 1)")
    parser.add_argument("--out", type=Path, default=Path("."), help="CSV folder")
    args = parser.parse_args()
    if args.baseline is None:
        args.baseline = 0 if args.quick or args.pps else 1
    try:
        run(**vars(args))
    except KeyboardInterrupt:
        sys.exit("Остановлено. Завершённые шаги сохранены.")
    except (OSError, ValueError) as error:
        sys.exit(f"UDP suite stopped: {error}")


if __name__ == "__main__":
    main()

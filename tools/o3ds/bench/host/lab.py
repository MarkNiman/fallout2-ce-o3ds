"""Stage Old 3DS Lab or copy its reports over anonymous FTPD on a trusted LAN."""
import argparse
import ftplib
import hashlib
import io
import ipaddress
import json
import math
from pathlib import Path
import re
import secrets
import struct

DIRECTORY = "/3ds/o3ds-bench"
BINARY = "o3ds-bench.3dsx"
RUN = re.compile(r"run-[0-9]{1,20}-[0-9]{2}\.json")
LAN = tuple(map(ipaddress.IPv4Network, ("192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8")))


def lan_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in network for network in LAN):
        raise argparse.ArgumentTypeError("expected a private LAN IPv4 address")
    return str(ip)


def binary(folder):
    path = folder / BINARY
    if not path.is_file():
        path = folder.parent / "build" / BINARY
    data = path.read_bytes()
    if len(data) < 32 or data[:4] != b"3DSX":
        raise ValueError("invalid 3DSX")
    header, reloc, version, flags, code, ro, rw, bss = struct.unpack_from("<HH6I", data, 4)
    if (header not in (32, 44) or reloc != 8 or version or flags or not code or rw < bss
            or len(data) < header + 3 * reloc + code + ro + rw - bss):
        raise ValueError("invalid or truncated 3DSX")
    manifest = path.with_name("SHA256SUMS")
    if manifest.exists():
        matches = []
        for line in manifest.read_text(encoding="utf-8-sig").splitlines():
            fields = line.split(maxsplit=1)
            if len(fields) == 2 and fields[1].lstrip("*") in (BINARY, "./" + BINARY):
                matches.append(fields[0].lower())
        if matches != [hashlib.sha256(data).hexdigest()]:
            raise ValueError("missing, ambiguous or mismatched 3DSX checksum")
    else:
        print("No SHA256SUMS found. Checking the header and FTP readback only.")
    return data


def names(ftp):
    if ftp.pwd().rstrip("/") != DIRECTORY:
        raise ValueError("unexpected FTP working directory")
    files = set()
    remaining = 256 * 1024

    def receive(line):
        nonlocal remaining
        remaining -= len(line.encode("utf-8")) + 2
        if remaining < 0:
            raise ValueError("directory listing too large")
        name = line.removeprefix(DIRECTORY + "/").removeprefix("./")
        if "/" in name or "\\" in name or "\x00" in name:
            raise ValueError("unexpected path in FTP listing")
        files.add(name)

    ftp.retrlines("NLST", receive)
    return files


def read_remote(ftp, name, maximum):
    content = bytearray()

    def receive(chunk):
        if len(content) + len(chunk) > maximum:
            raise ValueError("oversized file: " + name)
        content.extend(chunk)

    ftp.retrbinary("RETR " + name, receive)
    return bytes(content)


def install(ftp, data):
    try:
        ftp.cwd(DIRECTORY)
    except ftplib.error_perm as exc:
        if not str(exc).startswith("550"):
            raise
        ftp.mkd(DIRECTORY)
        ftp.cwd(DIRECTORY)
    stage = "stage-" + secrets.token_hex(10) + ".part"
    existing = {s.casefold() for s in names(ftp)}
    if BINARY in existing or stage in existing:
        raise FileExistsError("refusing to replace an existing benchmark or staging file")
    print("Uploading", stage)
    ftp.storbinary("STOR " + stage, io.BytesIO(data))
    if read_remote(ftp, stage, len(data)) != data:
        raise ValueError("readback failed, inspect " + stage)
    current = names(ftp)
    if stage not in current or BINARY in {s.casefold() for s in current}:
        raise ValueError("directory changed, inspect " + stage)
    ftp.rename(stage, BINARY)
    print("Verified and staged", DIRECTORY + "/" + BINARY)


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON field")
    return fields


def report_ok(doc):
    def finite(x):
        return type(x) in (int, float) and math.isfinite(x)

    def sample(p):
        return (isinstance(p, dict) and finite(p.get("t_s")) and p["t_s"] >= 0
                and all(k in p and (p[k] is None or finite(p[k]))
                        for k in ("percent", "mV", "pcb_C", "level_0_5"))
                and "charging" in p and (p["charging"] is None or type(p["charging"]) is bool))

    return (isinstance(doc, dict) and type(doc.get("schema")) is int and doc["schema"] == 1
            and isinstance(doc.get("build"), str) and doc["build"].isprintable() and doc["build"]
            and "model_id" in doc and (doc["model_id"] is None or
                                      type(doc["model_id"]) is int and 0 <= doc["model_id"] <= 255)
            and doc.get("mode") in ("local", "cpu", "memory", "storage", "graphics",
                                    "network", "network_probe", "battery")
            and doc.get("status") in ("ok", "incomplete", "cancelled")
            and finite(doc.get("seconds")) and doc["seconds"] >= 0
            and isinstance(doc.get("truncated"), bool)
            and isinstance(doc.get("errors"), list) and all(isinstance(e, str) for e in doc["errors"])
            and isinstance(doc.get("metrics"), dict) and len(doc["metrics"]) <= 80
            and all(isinstance(m, dict) and finite(m.get("value")) and isinstance(m.get("unit"), str)
                    for m in doc["metrics"].values())
            and isinstance(doc.get("power"), list) and len(doc["power"]) <= 128
            and all(sample(p) for p in doc["power"])
            and (doc["status"] != "ok" or (bool(doc["metrics"]) and not doc["errors"]
                                           and not doc["truncated"])))


def fetch(ftp, folder):
    ftp.cwd(DIRECTORY)
    entries = sorted(s for s in names(ftp) if RUN.fullmatch(s))
    if folder.is_symlink():
        raise ValueError("results directory must not be a symbolic link")
    folder.mkdir(exist_ok=True)
    copied = 0
    for name in entries:
        path = folder / name
        if path.exists():
            print("Already present, skipping", name)
            continue
        raw = read_remote(ftp, name, 128 * 1024)
        if not report_ok(json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)):
            raise ValueError("invalid report: " + name)
        with path.open("xb") as out:
            out.write(raw)
        copied += 1
    print(f"Copied {copied} of {len(entries)} reports to {folder.resolve()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "fetch"))
    parser.add_argument("address", type=lan_ip)
    args = parser.parse_args()
    try:
        if args.action == "install":
            data = binary(Path(__file__).resolve().parent)
        with ftplib.FTP() as ftp:
            ftp.connect(args.address, 5000, timeout=30)
            ftp.login()
            if args.action == "install":
                install(ftp, data)
            else:
                fetch(ftp, Path("results"))
    except (ValueError, OverflowError, RecursionError) + ftplib.all_errors as error:
        parser.exit(1, f"Transfer stopped: {error}\n")


if __name__ == "__main__":
    main()

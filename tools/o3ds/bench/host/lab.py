"""Install or update Old 3DS Lab and fetch its reports on a trusted LAN."""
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
MAX_APP = 8 * 1024 * 1024
PREVIOUS_SHA256 = "2eeb58744dd2eb756c649f49224c4a98bae3c581311a3e2e87578aa8fa4816b6"
RUN = re.compile(r"run-[0-9]{1,20}-[0-9]{2}\.json")
LAN = tuple(map(ipaddress.IPv4Network, ("192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8")))


def lan_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in network for network in LAN):
        raise argparse.ArgumentTypeError("expected a private LAN IPv4 address")
    return str(ip)


def check_header(data):
    if len(data) < 32 or data[:4] != b"3DSX":
        raise ValueError("invalid 3DSX")
    header, reloc, version, flags, code, ro, rw, bss = struct.unpack_from("<HH6I", data, 4)
    minimum = header + 3 * reloc + code + ro + rw - bss
    if (header not in (32, 44) or reloc != 8 or version or flags or not code or rw < bss
            or len(data) < minimum):
        raise ValueError("invalid or truncated 3DSX")
    return header, minimum


def check_lab(data):
    # The title prevents accidental updates of unrelated applications. It is
    # not a signature. Use packages obtained from a trusted build.
    if len(data) > MAX_APP:
        raise ValueError("benchmark too large")
    if hashlib.sha256(data).hexdigest() == PREVIOUS_SHA256:
        return
    header, minimum = check_header(data)
    if header == 44:
        offset, size = struct.unpack_from("<II", data, 32)
        if (offset >= minimum and size == 0x36C0 and offset + size <= len(data)
                and data[offset:offset + 4] == b"SMDH"):
            title = offset + 8 + 0x200  # English short description.
            name = data[title:title + 0x80].decode("utf-16-le").partition("\0")[0]
            if re.fullmatch(r"Old 3DS Lab(?: v?[0-9]+(?:\.[0-9]+)*)?", name):
                return
    raise ValueError("refusing to update an unrecognized application")


def binary(folder):
    path = folder / BINARY
    if not path.is_file():
        path = folder.parent / "build" / BINARY
    data = path.read_bytes()
    check_header(data)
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


def upload_stage(ftp, stage, data):
    print("Uploading", stage)
    ftp.storbinary("STOR " + stage, io.BytesIO(data))
    if read_remote(ftp, stage, len(data)) != data:
        raise ValueError("readback failed, inspect " + stage)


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
    upload_stage(ftp, stage, data)
    current = names(ftp)
    if stage not in current or BINARY in {s.casefold() for s in current}:
        raise ValueError("directory changed, inspect " + stage)
    ftp.rename(stage, BINARY)
    print("Verified and staged", DIRECTORY + "/" + BINARY)


def update(ftp, data):
    """Keep the old app under a new name until manual cleanup."""
    check_lab(data)
    ftp.cwd(DIRECTORY)
    existing = names(ftp)
    if {s for s in existing if s.casefold() == BINARY} != {BINARY}:
        raise ValueError("expected one existing " + BINARY + " (use install for a new app)")
    previous = read_remote(ftp, BINARY, MAX_APP)
    if previous == data:
        print("Already up to date. Verified", BINARY)
        return
    check_lab(previous)
    token = secrets.token_hex(10)
    stage, backup = "stage-" + token + ".part", "previous-" + token + ".bak"
    if {stage, backup} & {s.casefold() for s in existing}:
        raise FileExistsError("staging or backup name collision")
    upload_stage(ftp, stage, data)
    current = names(ftp)
    if (stage not in current or BINARY not in current or backup in {s.casefold() for s in current}
            or read_remote(ftp, BINARY, MAX_APP) != previous):
        raise ValueError("directory or target changed, inspect " + stage)
    print("Saving previous version as", backup, flush=True)
    try:
        ftp.rename(BINARY, backup)
        current = names(ftp)
        if backup not in current or stage not in current or BINARY in {s.casefold() for s in current}:
            raise ValueError("directory changed before activation")
        ftp.rename(stage, BINARY)
        if read_remote(ftp, BINARY, MAX_APP) != data:
            raise ValueError("final readback failed")
    except (ValueError,) + ftplib.all_errors as exc:
        # A timeout may mean a rename succeeded but its reply was lost.
        # Never overwrite an occupied target during recovery.
        recovery = f"inspect {BINARY}, {backup} and {stage}"
        try:
            current = names(ftp)
            if (backup in current and BINARY not in {s.casefold() for s in current}
                    and read_remote(ftp, backup, MAX_APP) == previous):
                ftp.rename(backup, BINARY)
                recovery = "previous version restored"
        except (ValueError,) + ftplib.all_errors as error:
            recovery += f" (recovery failed: {error})"
        raise OSError(f"update failed, {recovery}: {exc}") from exc
    print("Updated and verified", DIRECTORY + "/" + BINARY)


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
                                    "network", "network_probe", "battery", "suite")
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
    parser.add_argument("action", choices=("install", "update", "fetch"))
    parser.add_argument("address", type=lan_ip)
    args = parser.parse_args()
    try:
        if args.action in ("install", "update"):
            data = binary(Path(__file__).resolve().parent)
        with ftplib.FTP() as ftp:
            ftp.connect(args.address, 5000, timeout=30)
            ftp.login()
            if args.action == "install":
                install(ftp, data)
            elif args.action == "update":
                update(ftp, data)
            else:
                fetch(ftp, Path("results"))
    except (ValueError, OverflowError, RecursionError) + ftplib.all_errors as error:
        parser.exit(1, f"Transfer stopped: {error}\n")


if __name__ == "__main__":
    main()

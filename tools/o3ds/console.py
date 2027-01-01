#!/usr/bin/env python3
"""Stage verified test builds and manage profiling over a trusted local FTPD link."""
import argparse
import ftplib
import hashlib
import io
import ipaddress
import posixpath
import re
from pathlib import Path

GAME = "/3ds/fallout2"
FLAGS = tuple(f"o3ds-{kind}-profile.flag" for kind in ("render", "gameplay", "load", "menu"))
LOGS = tuple(name.replace(".flag", ".csv") for name in FLAGS) + ("alpha9-graphics-profile.csv",)
COMPAT = "o3ds-audio-compat.flag"


def names(ftp):
    return {posixpath.basename(x.rstrip("/")) for x in ftp.nlst()}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else hash_stream(f)


def hash_stream(f):
    h = hashlib.sha256()
    for chunk in iter(lambda: f.read(65536), b""):
        h.update(chunk)
    return h.hexdigest()


def expected_hash(path, sha):
    if sha is None:
        matches = []
        for line in path.with_name("SHA256SUMS").read_text().splitlines():
            fields = line.split(maxsplit=1)
            if len(fields) == 2 and fields[1].lstrip("*") == path.name:
                matches.append(fields[0])
        if len(matches) != 1:
            raise ValueError("SHA256SUMS must contain exactly one matching file")
        sha = matches[0]
    if not re.fullmatch(r"[a-fA-F0-9]{64}", sha):
        raise ValueError("Invalid SHA-256")
    return sha.lower()


def enter(ftp, path, create=False):
    ftp.cwd("/")
    for name in path.strip("/").split("/"):
        if create and name not in names(ftp):
            ftp.mkd(name)
        ftp.cwd(name)


def stage(ftp, path, supplied_sha=None):
    ext = path.suffix.lower()
    if ext not in (".cia", ".3dsx") or path.name != "fallout2-o3ds-test" + ext:
        raise ValueError("Select fallout2-o3ds-test.cia or fallout2-o3ds-test.3dsx")
    sha = expected_hash(path, supplied_sha)
    if digest(path) != sha:
        raise ValueError("Local file SHA-256 mismatch")
    with path.open("rb") as f:
        magic = f.read(4)
        if magic != (b"3DSX" if ext == ".3dsx" else bytes((32, 32, 0, 0))):
            raise ValueError("Invalid file header")
        f.seek(0)
        directory = "/cias" if ext == ".cia" else "/3ds/fallout2-o3ds-test"
        name = "fallout2-o3ds-test-" + sha[:12] + ext if ext == ".cia" else path.name
        enter(ftp, directory, create=True)
        part = name + ".part"
        if {name, part} & names(ftp):
            raise ValueError("Destination or .part exists; refusing to overwrite")
        ftp.storbinary("STOR " + part, f)
    remote = hashlib.sha256()
    ftp.retrbinary("RETR " + part, remote.update)
    if remote.hexdigest() != sha:
        raise ValueError("Remote SHA-256 mismatch; inspect/remove .part manually")
    if name in names(ftp):
        raise ValueError("Final filename now exists; refusing to overwrite")
    ftp.rename(part, name)
    print("Verified on SD:", directory + "/" + name)


def flags(ftp, wanted, enable):
    enter(ftp, GAME)
    current = names(ftp)
    for name in wanted:
        if enable and name not in current:
            ftp.storbinary("STOR " + name, io.BytesIO())
        elif not enable and name in current:
            # Only zero-byte marker files; preserve any unexpected contents.
            ftp.voidcmd("TYPE I")
            if ftp.size(name) != 0:
                raise ValueError("Refusing to remove nonempty marker: " + name)
            ftp.delete(name)
    print("Markers updated; restart the game.")


def collect(ftp, destination):
    enter(ftp, GAME)
    existing = names(ftp)
    destination.mkdir(parents=True, exist_ok=False)
    for name in LOGS:
        if name not in existing:
            continue
        part = destination / (name + ".part")
        with part.open("xb") as out:
            ftp.retrbinary("RETR " + name, out.write)
        part.rename(destination / name)
        print("Collected:", name)
    print("No SD files removed.")


def private_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise argparse.ArgumentTypeError("Specify an RFC1918 LAN IPv4 address")
    return str(ip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", type=private_ip, required=True)
    parser.add_argument("--port", type=int, default=5000)
    commands = parser.add_subparsers(dest="command", required=True)
    upload = commands.add_parser("stage")
    upload.add_argument("file", type=Path)
    upload.add_argument("--sha256")
    commands.add_parser("profiles").add_argument("mode", choices=["enable", "disable"])
    commands.add_parser("audio-mode").add_argument("mode", choices=["fast", "legacy"])
    commands.add_parser("collect").add_argument("directory", type=Path)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    try:
        with ftplib.FTP() as ftp:
            ftp.connect(args.host, args.port, timeout=120)
            ftp.login()
            if args.command == "stage":
                stage(ftp, args.file, args.sha256)
            elif args.command == "profiles":
                flags(ftp, FLAGS, args.mode == "enable")
            elif args.command == "audio-mode":
                flags(ftp, (COMPAT,), args.mode == "legacy")
            else:
                collect(ftp, args.directory)
    except (ValueError,) + ftplib.all_errors as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()

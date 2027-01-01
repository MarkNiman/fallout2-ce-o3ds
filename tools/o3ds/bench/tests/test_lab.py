"""In-memory FTP fixture. No LAN access required."""
import contextlib
import ftplib
import hashlib
import importlib.util
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("lab", Path(__file__).resolve().parents[1] / "host/lab.py")
lab = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lab)
APP = b"3DSX" + struct.pack("<HH6I", 32, 8, 0, 0, 4, 0, 0, 0) + bytes(28)
REPORT = b'{"schema":1,"mode":"cpu","status":"ok","build":"test","model_id":1,"seconds":2,"metrics":{"a":{"value":5,"unit":"ms"}},"errors":[],"truncated":false,"power":[]}'
RUN = "run-123456-00.json"


def app_with_icon(title, version):
    app = b"3DSX" + struct.pack("<HH6I", 44, 8, 0, 0, 4, 0, 0, 0)
    icon = bytearray(0x36C0)
    icon[:4] = b"SMDH"
    name = title.encode("utf-16-le")
    icon[0x208:0x208 + len(name)] = name
    return app + struct.pack("<III", 72, len(icon), 0) + bytes(24) + struct.pack("<I", version) + icon


OLD = app_with_icon("Old 3DS Lab", 1)
NEW = app_with_icon("Old 3DS Lab v0.2", 2)


class FakeFTP:
    def __init__(self):
        self.files = {}
        self.directory = None
        self.reads = []

    def cwd(self, path):
        if path != self.directory:
            raise ftplib.error_perm("550 no such directory")

    def pwd(self):
        return self.directory

    def mkd(self, path):
        assert path == lab.DIRECTORY
        self.directory = path

    def retrlines(self, command, callback):
        assert command == "NLST"
        for name in self.files:
            callback(self.directory + "/" + name)
            callback(name)

    def storbinary(self, command, buf):
        assert command.startswith("STOR stage-") and command.endswith(".part")
        self.files[command[5:]] = buf.read()

    def retrbinary(self, command, callback):
        assert command.startswith("RETR ")
        self.reads.append(command[5:])
        callback(self.files[command[5:]])

    def rename(self, old, new):
        assert (new == lab.BINARY or new.endswith(".bak")) and new not in self.files
        self.files[new] = self.files.pop(old)


class Transfers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.ftp = FakeFTP()
        self.ftp.mkd(lab.DIRECTORY)
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def test_header_and_checksum(self):
        path = self.path / lab.BINARY
        for bad in (b"bad", APP[:-1]):
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                lab.binary(self.path)
        path.write_bytes(APP)
        self.assertEqual(lab.binary(self.path), APP)
        manifest = self.path / "SHA256SUMS"
        for bad in ("", "0" * 64 + "  " + lab.BINARY):
            manifest.write_text(bad)
            with self.assertRaises(ValueError):
                lab.binary(self.path)
        manifest.write_text(hashlib.sha256(APP).hexdigest() + "  " + lab.BINARY)
        self.assertEqual(lab.binary(self.path), APP)

    def test_install_and_refuse_overwrite(self):
        self.ftp.directory = None
        lab.install(self.ftp, APP)
        self.assertEqual(self.ftp.files, {lab.BINARY: APP})
        self.assertTrue(self.ftp.reads[0].startswith("stage-"))
        self.ftp.files = {lab.BINARY.upper(): b"old"}
        with self.assertRaises(FileExistsError):
            lab.install(self.ftp, APP)
        self.assertEqual(self.ftp.files, {lab.BINARY.upper(): b"old"})

    def test_corruption_or_new_target_stops_rename(self):
        with patch.object(lab, "read_remote", return_value=b"bad"), self.assertRaises(ValueError):
            lab.install(self.ftp, APP)
        self.assertNotIn(lab.BINARY, self.ftp.files)
        def race(*_):
            self.ftp.files[lab.BINARY] = b"other"
            return APP
        with patch.object(lab, "read_remote", race), self.assertRaises(ValueError):
            lab.install(self.ftp, APP)
        self.assertEqual(self.ftp.files[lab.BINARY], b"other")

    def test_update_backs_up_then_rechecks_and_is_idempotent(self):
        self.ftp.files = {lab.BINARY: OLD, RUN: REPORT, "previous-old.bak": b"keep"}
        lab.update(self.ftp, NEW)
        self.assertEqual(self.ftp.files[lab.BINARY], NEW)
        self.assertEqual(self.ftp.files[RUN], REPORT)
        self.assertEqual(self.ftp.files["previous-old.bak"], b"keep")
        backups = [k for k, value in self.ftp.files.items() if value == OLD]
        self.assertEqual(len(backups), 1)
        self.assertTrue(backups[0].endswith(".bak"))
        self.assertEqual(self.ftp.reads[-1], lab.BINARY)
        before = self.ftp.files.copy()
        lab.update(self.ftp, NEW)
        self.assertEqual(self.ftp.files, before)

    def test_update_requires_expected_source_and_target(self):
        with self.assertRaises(ValueError):
            lab.update(self.ftp, NEW)
        for invalid in (APP, OLD[:-1], app_with_icon("Other program", 1), b"bad"):
            for target, source in ((invalid, NEW), (OLD, invalid)):
                self.ftp.files = {lab.BINARY: target}
                with self.assertRaises(ValueError):
                    lab.update(self.ftp, source)
                self.assertEqual(self.ftp.files, {lab.BINARY: target})

    def test_update_checks_previous_again_and_stops_on_corrupt_stage(self):
        original_upload = self.ftp.storbinary
        for change in ("corrupt", "race"):
            self.ftp.files = {lab.BINARY: OLD}

            def bad_upload(command, buf):
                original_upload(command, buf)
                self.ftp.files[lab.BINARY if change == "race" else command[5:]] = b"changed"

            with patch.object(self.ftp, "storbinary", side_effect=bad_upload), self.assertRaises(ValueError):
                lab.update(self.ftp, NEW)
            self.assertEqual(self.ftp.files[lab.BINARY], OLD if change == "corrupt" else b"changed")
            self.assertFalse(any(k.endswith(".bak") for k in self.ftp.files))

    def test_update_failed_activation_restores_only_to_unoccupied_target(self):
        rename = self.ftp.rename
        for occupied in (False, True):
            self.ftp.files = {lab.BINARY: OLD}

            def fail_activation(old, new):
                if old.endswith(".part"):
                    if occupied:
                        self.ftp.files[lab.BINARY] = b"unexpected"
                    raise ftplib.error_perm("550 simulated activation failure")
                rename(old, new)

            with patch.object(self.ftp, "rename", side_effect=fail_activation):
                with self.assertRaisesRegex(OSError, "inspect" if occupied else "restored"):
                    lab.update(self.ftp, NEW)
            self.assertEqual(self.ftp.files[lab.BINARY], b"unexpected" if occupied else OLD)
            self.assertIn(OLD, self.ftp.files.values())
            self.assertIn(NEW, self.ftp.files.values())

    def test_update_ambiguous_rename_does_not_replace_target(self):
        self.ftp.files = {lab.BINARY: OLD}
        rename = self.ftp.rename

        def lost_response(old, new):
            rename(old, new)
            if old.endswith(".part"):
                raise EOFError("disconnected")

        with patch.object(self.ftp, "rename", side_effect=lost_response), self.assertRaisesRegex(OSError, "inspect"):
            lab.update(self.ftp, NEW)
        self.assertEqual(self.ftp.files[lab.BINARY], NEW)
        self.assertIn(OLD, self.ftp.files.values())

    def test_fetch_suite(self):
        suite = REPORT.replace(b'"cpu"', b'"suite"')
        self.ftp.files = {RUN: suite}
        lab.fetch(self.ftp, self.path)
        self.assertEqual((self.path / RUN).read_bytes(), suite)

    def test_fetch_allowlist_and_no_clobber(self):
        self.ftp.files = {RUN: REPORT, "run-2-1.json": b"", "random.json": b"", lab.BINARY: APP}
        lab.fetch(self.ftp, self.path)
        self.ftp.files[RUN] = b"changed"
        lab.fetch(self.ftp, self.path)
        self.assertEqual(self.ftp.reads, [RUN])
        self.assertEqual((self.path / RUN).read_bytes(), REPORT)

    def test_fetch_rejected(self):
        for name, data in (("../" + RUN, REPORT), (RUN, b"{}"), (RUN, b" " * 131073),
                           (RUN, REPORT.replace(b'"value":5', b'"value":NaN'))):
            self.ftp.files = {name: data}
            with self.assertRaises(ValueError):
                lab.fetch(self.ftp, self.path)
            self.assertFalse((self.path / RUN).exists())
        self.ftp.files = {"a" * 131074: REPORT}
        with self.assertRaises(ValueError):
            lab.names(self.ftp)


if __name__ == "__main__":
    unittest.main()

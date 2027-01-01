"""Run the actual v0.2 PC programs against the C server on ephemeral loopback."""
import csv
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = "0123456789" * 4
sys.path.insert(0, str(ROOT / "host"))
import lab
import suite


class Session(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.exe = Path(cls.temp.name) / "server"
        subprocess.run([
            os.environ.get("HOST_CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra",
            "-Werror", "-pthread", "-D_POSIX_C_SOURCE=200809L", "-DBENCH_HOST",
            '-DBENCH_BUILD="' + BUILD + '"', "-Iinclude", "source/network.c",
            "source/suite.c", "source/rxengine.c", "source/report.c",
            "tests/suite_host.c", "-o", str(cls.exe)
        ], cwd=ROOT, check=True)

    def start(self, cancel=0):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.proc = subprocess.Popen([self.exe, self.dir, str(cancel)],
                                     stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.proc.communicate)
        self.addCleanup(self.proc.kill)
        line = self.proc.stdout.readline()
        self.port = int(re.search(r"127\.0\.0\.1:(\d+)", line)[1])

    def run_cli(self, script, *args):
        return subprocess.run([sys.executable, "-B", ROOT / "host" / script,
                               "127.0.0.1", "--port", str(self.port), *args],
                              stdin=subprocess.DEVNULL, cwd=self.dir, text=True,
                              capture_output=True, timeout=45)

    def report(self):
        self.proc.communicate(timeout=5)
        self.assertEqual(self.proc.returncode, 0)
        doc = json.loads((self.dir / "run-1-00.json").read_text())
        self.assertTrue(lab.report_ok(doc))
        return doc

    def csv_rows(self, prefix):
        path, = self.dir.glob(prefix + "-*.csv")
        with path.open(encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    def test_one_connection_full_matrix_and_references(self):
        self.start()
        ret = self.run_cli("suite.py", "--quick", "--baseline", "2")
        self.assertEqual(ret.returncode, 0, ret.stdout + ret.stderr)
        doc = self.report()
        self.assertEqual(doc["status"], "ok", doc["errors"])
        refs = self.csv_rows("reference")
        self.assertEqual(len(refs), 2)
        for i, ref in enumerate(refs, 1):
            for k in ("tcp_rx", "tcp_tx", "udp_rx", "udp_tx", "udp_tx_loss"):
                self.assertAlmostEqual(doc["metrics"][f"ref{i}.{k}"]["value"],
                                       float(ref[k]), delta=max(0.001, float(ref[k])*1e-8))
        rows = self.csv_rows("suite")
        self.assertEqual(len(rows), len(doc["trials"]))
        self.assertEqual(len([r for r in rows if r["phase"] == "matrix"]), 24)
        self.assertEqual({int(r["size"]) for r in rows}, {256, 512, 1024, 1200, 1400})
        self.assertEqual({int(r["request_buf_bytes"]) for r in rows}, {0, 32768, 131072})
        self.assertEqual({int(r["threaded"]) for r in rows}, {0, 1})
        for row, trial in zip(rows, doc["trials"]):
            data = dict(zip(doc["trial_fields"], trial))
            self.assertEqual(row["build"], BUILD)
            self.assertEqual(data["skipped"], 0)
            for k in suite.REPORT_FIELDS + ("size", "packets", "batch", "threaded"):
                self.assertEqual(data[k], int(row[k]), k)
            self.assertEqual(data["pps"], int(row["target_pps"]))
            self.assertEqual(data["requested_bytes"], int(row["request_buf_bytes"]))

    def test_compatibility_sweep_no_keys(self):
        self.start()
        ret = self.run_cli("udp_steps.py", "--quick", "--pps", "250", "400")
        self.assertEqual(ret.returncode, 0, ret.stdout + ret.stderr)
        self.assertEqual(self.report()["status"], "ok")
        self.assertEqual([int(r["target_pps"]) for r in self.csv_rows("suite")],
                         [250, 250, 400, 400])

    def test_cancel_after_first_row_preserves_partial_data(self):
        self.start(cancel=1)
        ret = self.run_cli("suite.py", "--quick", "--pps", "200", "300")
        self.assertNotEqual(ret.returncode, 0)
        doc = self.report()
        self.assertEqual(doc["status"], "cancelled")
        self.assertEqual(len(doc["trials"]), 1)
        self.assertEqual(len(self.csv_rows("suite")), 1)

    def test_bad_or_incomplete_request(self):
        for request in (struct.pack("!7I", 7, 16, 1401, 1, 0, 0, 1000), b"ab", bytes(28)):
            self.start()
            with socket.create_connection(("127.0.0.1", self.port), timeout=3) as tcp:
                self.assertEqual(suite.handshake(tcp), BUILD)
                tcp.sendall(request)
            self.assertEqual(self.report()["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()

"""Build the same network implementation against POSIX; connect to loopback only."""
import importlib.util
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bench_network", ROOT / "host/network.py")
peer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(peer)

SHIM = r"""
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <signal.h>
#include "bench.h"
#include "network.h"
#include "suite.h"
void bench_trial(const SuiteTrial *t) { (void)t; }
double bench_now(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec + now.tv_nsec * 1e-9;
}
bool bench_cancelled(void) { return getenv("BENCH_TEST_ABORT") != NULL; }
void bench_status(const char *msg) { puts(msg); fflush(stdout); }
void bench_metric(const char *key, double value, const char *unit) {
    printf("%s %.8f %s\n", key, value, unit);
}
void bench_error(const char *key, const char *msg) { printf("error: %s %s\n",key,msg); }
int main(void) { signal(SIGPIPE, SIG_IGN); bench_network(); return 0; }
"""


class NetworkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.server = Path(cls.temp.name) / "net-test"
        subprocess.run([os.environ.get("HOST_CC", "cc"), "-std=c11", "-O2", "-Wall",
                        "-Wextra", "-Werror", "-DBENCH_HOST", "-D_POSIX_C_SOURCE=200809L",
                        "-I", str(ROOT / "include"), str(ROOT / "source/network.c"),
                        "-pthread", str(ROOT / "source/suite.c"), str(ROOT / "source/rxengine.c"),
                        "-x", "c", "-", "-o", str(cls.server)], input=SHIM, text=True, check=True)

    def start(self, abort=False):
        env = os.environ.copy()
        if abort:
            env["BENCH_TEST_ABORT"] = "1"
        proc = subprocess.Popen([self.server], stdout=subprocess.PIPE, text=True, env=env)
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        line = proc.stdout.readline()
        match = re.search(r"127\.0\.0\.1:(\d+)", line)
        self.assertIsNotNone(match, line)
        return proc, int(match[1])

    def test_roundtrip(self):
        proc, port = self.start()
        report = peer.measure("127.0.0.1", port)
        output = proc.communicate(timeout=4)[0]
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("error:", output)
        metrics = {k: float(v) for k, v in re.findall(r"^(\w+) ([0-9.]+) ", output, re.M)}
        for key, value in report.items():
            self.assertAlmostEqual(metrics[key], value, places=5)
        for direction in ("rx", "tx"):
            self.assertGreater(metrics["tcp_" + direction], 0)
            self.assertGreater(metrics["udp_" + direction], 0)
            self.assertTrue(0 <= metrics["udp_" + direction + "_loss"] <= 100)
            self.assertTrue(0 <= metrics["tcp_" + direction + "_poll"] <= 100)

    def test_udp_holes_duplicates_cookie_and_order(self):
        proc, port = self.start()

        def sparse(udp, cookie, packets):
            start = peer.clock()
            for tag, seq in [(cookie, 7), (cookie, 5), (cookie, 7),
                             (cookie ^ 1, 9), (cookie, packets)]:
                udp.send(peer.struct.pack("!II", tag, seq) + bytes(peer.PACKET - 8))
            return peer.duration(start)

        with patch.object(peer, "send_udp", sparse):
            report = peer.measure("127.0.0.1", port)
        output = proc.communicate(timeout=4)[0]
        self.assertNotIn("error:", output)
        self.assertEqual(report["udp_rx_loss"], 100 * 158 / 160)

    def test_incomplete_tcp_does_not_publish_throughput(self):
        proc, port = self.start()
        with socket.create_connection(("127.0.0.1", port), timeout=3) as tcp:
            peer.send(tcp, peer.MAGIC, 1)
            self.assertEqual(peer.read(tcp), 256 * 1024)
            self.assertEqual(peer.read(tcp), 160)
            tcp.sendall(b"short")
        output = proc.communicate(timeout=4)[0]
        self.assertIn("TCP failed", output)
        self.assertNotIn("tcp_rx ", output)

    def test_bad_handshake(self):
        proc, port = self.start()
        with socket.create_connection(("127.0.0.1", port), timeout=3) as tcp:
            peer.send(tcp, 0)
            self.assertEqual(tcp.recv(1), b"")
        self.assertIn("Handshake failed", proc.communicate(timeout=4)[0])

    def test_cancel_listener(self):
        proc, _ = self.start(abort=True)
        self.assertNotIn("error:", proc.communicate(timeout=4)[0])
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()

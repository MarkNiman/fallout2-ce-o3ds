"""No hardware required. Test the scheduled PC protocol independently of the C peer."""
import contextlib
import csv
import importlib.util
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import ANY, Mock, patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("suite", ROOT / "host/suite.py")
s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(s)


def reply(received=24, sent_us=250000, buf_status=0, actual=8192):
    return struct.pack("!16I", received, 260000, 10, 550000, 28, 3500, 0, 0, 1,
                       1, 25 - received, 4, 30000 if received else 0, sent_us, buf_status, actual)


def sample(case, loss):
    return dict(status="ok", size=case.size, batch=case.batch, target_pps=case.pps,
                offered_pps=case.pps, request_buf_bytes=case.buffer, actual_buf_bytes=4096,
                threaded=case.threaded, goodput_Bps=case.pps * 1192 * (1 - loss / 100),
                loss_pct=loss)


def stats(case):
    return {k: v for k, v in sample(case, 0).items()
            if k in s.REPORT_FIELDS + s.DERIVED + ("status",)}


class SuiteTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def test_plan(self):
        plan = s.matrix()
        self.assertEqual(len(plan), 24)
        self.assertEqual(len(set(plan)), len(plan))
        self.assertEqual({c.buffer for c in plan}, {0, 32768, 131072})
        self.assertEqual({c.size for c in plan}, {256, 512, 1024, 1200, 1400})
        self.assertEqual({c.pps for c in plan if c.threaded}, {500, 1000})
        for c in plan:
            self.assertTrue(100 <= c.pps <= 1200)
            if c.size != 1200 and c.pps != 500:
                self.assertAlmostEqual((c.size - 8) * c.pps / 238400, 1, delta=0.005)

    def test_invalid_options_before_connection(self):
        with patch.object(s.socket, "create_connection") as connect:
            for kwargs in (dict(pps=[]), dict(pps=[99]), dict(pps=[1201]), dict(pps=[500] * 25),
                           dict(repeats=9), dict(pps=[500] * 20, repeats=7),
                           dict(loss=float("nan")), dict(port=0), dict(baseline=7)):
                with self.assertRaises(ValueError):
                    s.run("127.0.0.1", out=self.out, **kwargs)
            with self.assertRaises(ValueError):
                s.run("8.8.8.8", out=self.out)
            connect.assert_not_called()

    def test_protocol_fragmentation_skip_and_failure(self):
        tcp = Mock()
        tcp.recv.side_effect = [b"O", b"3B2", b"sha", bytes(37), b"SKIP", b"SKIP", b""]
        self.assertEqual(s.handshake(tcp), "sha")
        udp = Mock()
        row = s.measure(tcp, udp, 42, s.Case(500, threaded=1), 1000)
        self.assertEqual(row, {"status": "thread_unavailable"})
        tcp.sendall.assert_called_with(struct.pack("!7I", 42, 1000, 1200, 32, 1, 0, 500))
        with self.assertRaises(ValueError):
            s.measure(tcp, udp, 43, s.Case(500), 1000)
        udp.send.assert_not_called()
        with self.assertRaises(ConnectionError):
            s.handshake(tcp)

    def test_datagrams(self):
        udp = Mock()
        udp.send.return_value = 256
        _, stamps = s.send_udp(udp, 17, s.Case(1200, 256), 16)
        self.assertEqual(len(stamps), 16)
        for seq, call in enumerate(udp.send.call_args_list):
            self.assertEqual(call.args[0], struct.pack("!II", 17, seq) + bytes(248))
        udp.send.return_value = 255
        with self.assertRaises(OSError):
            s.send_udp(udp, 17, s.Case(1200, 256), 16)

    def test_statistics(self):
        case = s.Case(100)
        stamps = [i / 100 for i in range(25)]
        r = s.decode(reply(), case, 25, 250000, stamps)
        self.assertEqual(r["loss_pct"], 4)
        self.assertEqual(r["poll_avg_us"], 55000)
        self.assertEqual(r["recv_avg_us"], 125)
        self.assertEqual(r["offer_Bps"], 119200)
        self.assertAlmostEqual(r["goodput_Bps"], 1192 * 24 / .26)
        self.assertTrue(s.usable(dict(r, target_pps=100)))
        self.assertEqual(s.decode(reply(0), case, 25, 250000, stamps)["loss_pct"], 100)
        opt = case._replace(buffer=32768)
        for code, actual, status in ((1, 0, "buffer_unverified"), (2, 8192, "buffer_rejected")):
            r = s.decode(reply(buf_status=code, actual=actual), opt, 25, 250000, stamps)
            self.assertEqual(r["status"], status)
            self.assertFalse(s.usable(r))
        for bad in (reply(sent_us=42), reply(buf_status=1), reply(25)):
            with self.assertRaises(ValueError):
                s.decode(bad, case, 25, 250000, stamps)

    def test_adaptive_refinement_and_confirmation(self):
        base = [dict(sample(s.Case(p), loss), phase="matrix") for p, loss in
                [(200, 0.1), (300, 1.6), (500, 13), (1000, 75)]]
        def trial(c, phase, i):
            return sample(c, 0.8 if c.pps <= 250 else 1.5)

        result = s.search(base, 32, 1, False, trial)
        self.assertEqual(result["target_pps"], 250)

        def optimistic(c, phase, i):
            return sample(c, 0 if phase == "refine" or c.pps <= 200 else 2)

        result = s.search(base, 32, 1, False, optimistic)
        self.assertEqual(result["target_pps"], 200)
        self.assertIsNone(s.search(base, 32, 1, False, lambda c, *args: sample(c, 50)))
        result = s.search(base, 32, 1, False, lambda c, *args: dict(sample(c, 0), offered_pps=1))
        self.assertIsNone(result)

    def sessions(self):
        ctx = contextlib.ExitStack()
        self.addCleanup(ctx.close)
        tcp = ctx.enter_context(patch.object(s.socket, "create_connection")).return_value.__enter__.return_value
        udp = ctx.enter_context(patch.object(s.socket, "socket")).return_value.__enter__.return_value
        tcp.recv.side_effect = [b"O3B2", b"local" + bytes(35), b"DONE"]
        reference = Mock()
        ctx.enter_context(patch.dict(sys.modules, network=reference))
        ref = ctx.enter_context(patch.object(s, "measure", side_effect=lambda t, u, k, c, n: stats(c)))
        return tcp, udp, reference, ref

    def test_default_single_session_and_paired_order(self):
        tcp, udp, network, ref = self.sessions()
        rows = s.run("127.0.0.1", out=self.out, baseline=1)
        network.run_reference.assert_called_once_with(tcp, udp, 1, self.out, "local", ANY, ANY)
        self.assertEqual(tcp.sendall.call_count, 2)
        tcp.sendall.assert_called_with(bytes(28))
        self.assertEqual(len({c.args[2] for c in ref.call_args_list}), len(rows))
        self.assertEqual([call.args[3] for call in ref.call_args_list[:72]],
                         s.matrix() + s.matrix()[::-1] + s.matrix())
        self.assertEqual(len([r for r in rows if r["phase"] == "confirm"]), 2)
        self.assertEqual({r["pairs"] for r in s.comparisons(rows)}, {3})
        self.assertEqual(len(list(s.comparisons(rows))), 8)
        for c in ref.call_args_list:
            self.assertIs(c.args[0], tcp)
            self.assertIs(c.args[1], udp)
            self.assertEqual(c.args[4], 2 * c.args[3].pps)

    def test_custom_sweep_same_rate_repeated(self):
        self.sessions()
        rows = s.run("127.0.0.1", out=self.out, pps=[500, 250, 500])
        self.assertEqual([r["target_pps"] for r in rows], [500, 500, 250, 250, 500, 500])
        self.assertEqual([r["batch"] for r in rows], [1, 32] * 3)
        self.assertEqual([r["pairs"] for r in s.comparisons(rows)], [1, 2])
        rows[1]["actual_buf_bytes"] *= 2
        self.assertEqual([r["pairs"] for r in s.comparisons(rows)], [1, 1])

    def test_custom_reverse_pair_order(self):
        self.sessions()
        rows = s.run("127.0.0.1", out=self.out, pps=[200, 300], repeats=2)
        self.assertEqual([r["target_pps"] for r in rows], [200, 200, 300, 300] * 2)
        self.assertEqual([r["batch"] for r in rows], [1, 32, 1, 32, 32, 1, 32, 1])

    def test_preserve_partial_csv(self):
        _, _, _, ref = self.sessions()
        ref.side_effect = [stats(s.Case(200, batch=1)), ConnectionError("cancel")]
        with self.assertRaises(ConnectionError):
            s.run("127.0.0.1", out=self.out, quick=True)
        with next(self.out.glob("suite-*.csv")).open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["build"], "local")
        self.assertEqual(rows[0]["packets"], "50")


if __name__ == "__main__":
    unittest.main()

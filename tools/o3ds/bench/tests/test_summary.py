import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "host/summary.py"


class SummaryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.results = Path(tmp.name) / "results"
        self.results.mkdir()

    def report(self, name, value=10, unit="MiB/s", **changes):
        data = dict(schema=1, build="abcd", mode="memory", model_id=1,
                    seconds=1.52, power=[], status="ok", errors=[], truncated=False,
                    metrics={"mem.copy1m": {"value": value, "unit": unit}})
        data.update(changes)
        path = self.results / (name + ".json")
        path.write_text(json.dumps(data), encoding="utf-8")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), *args], cwd=self.results.parent,
                              text=True, capture_output=True)

    def test_grouping_and_counts(self):
        self.report("a", 5)
        self.report("b", 3)
        self.report("c", 500, mode="local")
        self.report("d", 400, build="other")
        self.report("e", 300, model_id=None)
        self.report("f", 600, unit="KiB/s")
        proc = self.run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        rows = proc.stdout.splitlines()[1:]
        self.assertEqual(len(rows), 5)
        self.assertIn("abcd\tmemory\t1\tmem.copy1m\tMiB/s\t2\t4\t3\t5", rows)
        self.assertIn("abcd\tmemory\tunknown\tmem.copy1m\tMiB/s\t1\t300\t300\t300", rows)

    def test_rejects_whole_bad_runs(self):
        self.report("valid", 3)
        self.report("cancelled", status="cancelled")
        self.report("incomplete", status="incomplete")
        self.report("bad", value=True)
        self.report("unknown", schema=2)
        self.report("truncated", truncated=True)
        self.report("nan", metrics={"mem.copy1m": {"unit": "MiB/s", "value": 9},
                                    "second": {"unit": "s", "value": float("nan")}})
        (self.results / "broken.json").write_text("[", encoding="utf-8")
        proc = self.run_cli(str(self.results))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr.count("Skipping"), 7)
        self.assertEqual(proc.stdout.splitlines()[1:],
                         ["abcd\tmemory\t1\tmem.copy1m\tMiB/s\t1\t3\t3\t3"])

    def test_no_valid_input(self):
        self.assertEqual(self.run_cli().returncode, 1)
        self.assertEqual(self.run_cli("missing").returncode, 2)


if __name__ == "__main__":
    unittest.main()

import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
import console

spec = importlib.util.spec_from_file_location("profile_report", Path(__file__).with_name("profile-report.py"))
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


class FakeFTP:
    def __init__(self):
        self.dirs = {"/": {"3ds", "cias"}, "/3ds": {"fallout2"}, "/3ds/fallout2": set(), "/cias": set()}
        self.files = {}
        self.path = "/"
        self.corrupt = False

    def cwd(self, name):
        self.path = name if name.startswith("/") else self.full(name)
        if self.path not in self.dirs:
            raise ValueError("missing directory")

    def full(self, name):
        return self.path.rstrip("/") + "/" + name

    def nlst(self):
        return [self.full(n) for n in self.dirs[self.path]]

    def mkd(self, name):
        self.dirs[self.path].add(name)
        self.dirs[self.full(name)] = set()

    def storbinary(self, command, f):
        name = command.split(" ", 1)[1]
        self.dirs[self.path].add(name)
        self.files[self.full(name)] = f.read()

    def retrbinary(self, command, sink):
        data = self.files[self.full(command.split(" ", 1)[1])]
        sink(data + (b"bad" if self.corrupt else b""))

    def rename(self, old, new):
        self.files[self.full(new)] = self.files.pop(self.full(old))
        self.dirs[self.path].remove(old)
        self.dirs[self.path].add(new)

    def voidcmd(self, command):
        pass

    def size(self, name):
        return len(self.files[self.full(name)])

    def delete(self, name):
        del self.files[self.full(name)]
        self.dirs[self.path].remove(name)


class TestTools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ftp = FakeFTP()
        self.file = self.root / "fallout2-o3ds-test.cia"
        self.file.write_bytes(b"\x20\x20\x00\x00test")
        self.sha = hashlib.sha256(self.file.read_bytes()).hexdigest()
        (self.root / "SHA256SUMS").write_text(f"{self.sha}  {self.file.name}\n")

    def test_stage_and_no_overwrite(self):
        console.stage(self.ftp, self.file)
        name = f"/cias/fallout2-o3ds-test-{self.sha[:12]}.cia"
        self.assertEqual(self.ftp.files[name], self.file.read_bytes())
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            console.stage(self.ftp, self.file)

    def test_corruption_not_finalized(self):
        self.ftp.corrupt = True
        with self.assertRaisesRegex(ValueError, "Remote SHA"):
            console.stage(self.ftp, self.file)
        self.assertTrue(all(key.endswith(".part") for key in self.ftp.files))

    def test_bad_local_hash(self):
        with self.assertRaisesRegex(ValueError, "Local file"):
            console.stage(self.ftp, self.file, "0" * 64)
        self.assertFalse(self.ftp.files)

    def test_flags_preserve_other_files(self):
        console.flags(self.ftp, console.FLAGS, True)
        self.ftp.storbinary("STOR save.dat", __import__("io").BytesIO(b"save"))
        console.flags(self.ftp, console.FLAGS, False)
        self.assertEqual(self.ftp.files, {console.GAME + "/save.dat": b"save"})

    def test_collect_allowlist(self):
        self.ftp.cwd(console.GAME)
        for name in ("save.dat", console.LOGS[0]):
            self.ftp.storbinary("STOR " + name, __import__("io").BytesIO(b"data"))
        dest = self.root / "logs"
        console.collect(self.ftp, dest)
        self.assertEqual([p.name for p in dest.iterdir()], [console.LOGS[0]])
        self.assertEqual(len(self.ftp.files), 2)

    def test_summary(self):
        (self.root / "o3ds-gameplay-profile.csv").write_text("1000,20,100,200,300,400\n2000,10,50,0,0,0\n")
        (self.root / "o3ds-menu-profile.csv").write_text("menu,total,10\nmenu,total,20\n")
        metrics, counts = report.summarize(self.root)
        self.assertEqual(metrics["gameplay loop frames/s"], 10)
        self.assertEqual(metrics["gameplay stage 0 ms/loop"], 5)
        self.assertEqual(metrics["menu menu/total median ms"], 15)
        self.assertEqual(counts["menu menu/total"], 2)


if __name__ == "__main__":
    unittest.main()

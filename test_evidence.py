import datetime as dt
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import evidence as ev
from evidence.adapters import adapt

BASE = Path(ev.__file__).parent
T = dt.datetime(2024, 1, 1, tzinfo=ev.UTC)
EVENT = dict(schema_version=1, run_id="run", event_id="e1", producer="lab",
             task="外部 <script>alert(1)</script>", observed_at="2024-01-01T00:00:00Z",
             environment="unknown", data_version="v1", kind="demo",
             status="running", heartbeat_ttl_seconds=60)


class TestEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.s = ev.Store("store")

    def test_replay_and_bundle(self):
        head = self.s.emit(EVENT)
        key = self.s.bundle()
        self.assertEqual(self.s.bundle(), key)
        self.s.emit(dict(EVENT, event_id="e2", status="completed"))
        self.assertEqual(ev.replay(self.s.load())[1]["previous_sha256"], head)
        self.assertEqual(len(ev.replay(self.s.load(key))), 1)
        self.assertNotEqual(ev.digest(self.s.load()), key)
        (self.s.root / (key+".jsonl")).write_bytes(self.s.load())
        with self.assertRaises(ValueError):
            self.s.load(key)

    def test_reject_corruption(self):
        self.s.emit(EVENT)
        self.s.emit(dict(EVENT, event_id="e2"))
        data = self.s.load()
        first, second = data.splitlines(keepends=True)
        for bad in (b"", data[:-1], data[:-15], first+first, second+first,
                    b" "+data, data.replace(b"lab", b"LAB"), data+b"\n"):
            self.s.log.write_bytes(bad)
            with self.assertRaises(ValueError):
                self.s.emit(dict(EVENT, event_id="e3"))
            self.assertEqual(self.s.load(), bad)

    def test_duplicate_inconsistent_and_rollback(self):
        self.s.emit(EVENT)
        for update in ({}, {"producer":"x"}, {"observed_at":"2023-01-01T00:00:00Z"}):
            with self.assertRaises(ValueError):
                self.s.emit(dict(EVENT, **({"event_id":"e2", **update} if update else {})))
        self.assertEqual(len(ev.replay(self.s.load())), 1)

    def test_lock_and_crash(self):
        self.s.emit(EVENT)
        data = self.s.load()
        with self.s.writer(), self.assertRaises(FileExistsError):
            self.s.emit(dict(EVENT, event_id="e2"))
        with patch("evidence.os.replace", side_effect=OSError), self.assertRaises(OSError):
            self.s.emit(dict(EVENT, event_id="e2"))
        self.assertEqual(self.s.load(), data)
        self.s.emit(dict(EVENT, event_id="e2"))

    def test_expiry(self):
        self.s.emit(EVENT)
        for age, status in ((-1,"unknown"), (59,"running"), (60,"unknown"), (360,"unknown")):
            self.s.project(now=T + dt.timedelta(seconds=age))
            row = ev.decode(ev.read(self.s.root/"project_status.json"))["projects"][0]
            self.assertEqual(row["updated_at"], EVENT["observed_at"])
            self.assertEqual(row["status"], status)
            self.assertIsNone(row["progress"])

    def test_dashboard(self):
        import dashboard
        self.s.emit(dict(EVENT, progress=dict(current=0,total=3,unit="行")))
        self.s.project(now=T)
        rows, error = dashboard.normalize(dashboard.read_snapshot(self.s.root/"project_status.json"),T)
        self.assertFalse(error)
        self.assertEqual(rows[0]["progress"], (0,3,"行"))
        html = dashboard.render(rows, error, T)
        self.assertNotIn(EVENT["task"], html)
        self.assertIn("&lt;script&gt;", html)

    def test_schema(self):
        for fields in (dict(status="failed"), dict(schema_version=True), dict(status="ok"),
                       dict(heartbeat_ttl_seconds=361), dict(heartbeat_ttl_seconds=True),
                       dict(observed_at="2024-02-30T10:00:00Z"), dict(task="a\nb"),
                       dict(sequence=1), dict(command="curl"), dict(run_id="../evil"),
                       dict(progress=dict(current=2,total=1,unit="steps"))):
            with self.assertRaises(ValueError):
                self.s.emit(dict(EVENT, **fields))
        for raw in (b'{"a":1,"a":2}', b'\xff', b'NaN', b'1e999'):
            with self.assertRaises(ValueError):
                ev.decode(raw)
        Path("large").write_bytes(b"x"*(ev.INPUT_LIMIT+1))
        with self.assertRaises(ValueError):
            ev.read(Path("large"))

    def test_paths(self):
        for name in ("..", "../x", "/tmp", "NUL.txt", "x:ads", "x.", "C:\\x", "\\\\server\\x"):
            with self.assertRaises(ValueError):
                ev.leaf(name)
        Path("other").mkdir()
        with self.assertRaises(ValueError):
            ev.Store("other").emit(EVENT)
        self.s.emit(EVENT)
        with self.assertRaises(ValueError):
            self.s.load("../x")
    def test_hardlink(self):
        self.s.emit(EVENT)
        try:
            os.link(self.s.log, "alias")
        except PermissionError:
            self.skipTest("hardlink privilege unavailable")
        with self.assertRaises(ValueError):
            self.s.load()

    def test_symlink(self):
        Path("outside").mkdir()
        try:
            Path("store").symlink_to("outside", target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            import _winapi
            try:
                _winapi.CreateJunction(str(Path("outside").absolute()), str(Path("store").absolute()))
            except PermissionError:
                self.skipTest("junction and symlink privileges unavailable")
        with self.assertRaises(ValueError):
            self.s.emit(EVENT)
        self.assertFalse(list(Path("outside").iterdir()))

    def test_symlink_mode(self):
        import stat
        from types import SimpleNamespace
        with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=stat.S_IFLNK)):
            for directory in (True, False):
                with self.assertRaises(ValueError):
                    ev.guard(Path("link"), directory)

    def test_adapters(self):
        for source in ("market","course"):
            raw = ev.read(BASE/(source+".json"))
            fields = adapt(source, raw, source, source, EVENT["observed_at"])
            self.s.emit(fields)
            self.assertEqual(fields["source_sha256"], ev.digest(raw))
            obj = ev.decode(raw)
            obj["secret"] = "DO_NOT_EXPORT"
            obj["command"] = "touch sentinel"
            extra = adapt(source, ev.canonical(obj), source, source, EVENT["observed_at"])
            self.assertNotIn(b"DO_NOT_EXPORT", ev.canonical(extra))
            self.assertFalse(Path("sentinel").exists())
            obj["mode"] = "REAL"
            with self.assertRaises(ValueError):
                adapt(source, ev.canonical(obj), source, source, EVENT["observed_at"])
        a,b = ev.replay(self.s.load())
        self.assertEqual(a["comparison"]["snapshots"], b["comparison"]["snapshots"])
        self.assertEqual(b["comparison"]["replay"], "equal")
        obj["mode"] = "SYNTHETIC_ONLY"
        obj["replay"]["equal"] = False
        self.s.emit(adapt("course", ev.canonical(obj), "course", "failure", EVENT["observed_at"]))
        rows = ev.decode(ev.snapshot(ev.replay(self.s.load()), T))["projects"]
        self.assertEqual(rows[1]["status"], "stopped")
        self.assertIn("mismatch", rows[1]["result"])

    def test_provenance_and_axis_validation(self):
        raw = ev.read(BASE / "market.json")
        fields = adapt("market", raw, "market", "m1", EVENT["observed_at"])
        self.assertEqual(fields["source_provenance"], "operator_asserted")
        self.s.emit(fields)
        row = ev.decode(ev.snapshot(ev.replay(self.s.load()), T + dt.timedelta(days=1)))["projects"][0]
        self.assertIn("not independently authenticated", row["result"])
        self.assertIn("operator_asserted", row["result"])
        missing = dict(fields, event_id="m2")
        missing.pop("source_provenance")
        with self.assertRaises(ValueError):
            self.s.emit(missing)
        for change in ("duplicate", "invalid_status", "invalid_axis"):
            obj = ev.decode(raw)
            d = obj["differences"]
            if change == "duplicate":
                for k in ("before_axes", "after_axes"):
                    d[k][1]["id"] = d[k][0]["id"]
            elif change == "invalid_status":
                d["before_axes"][0]["status"] = "market prediction guaranteed"
            else:
                for k in ("before_axes", "after_axes"):
                    d[k][0]["id"] = "other"
            with self.assertRaises(ValueError):
                adapt("market", ev.canonical(obj), "market", "m2", EVENT["observed_at"])

    def test_process_lock_and_interrupted_writer(self):
        self.s.emit(EVENT)
        original = self.s.load()
        env = dict(os.environ, PYTHONPATH=str(BASE.parent))
        def child(code):
            return subprocess.run([sys.executable, "-B", "-c", code], env=env,
                                  capture_output=True, timeout=10)
        with self.s.writer():
            result = child("from evidence import Store; Store('store').bundle()")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"FileExistsError", result.stderr)
        result = child("from evidence import Store; import os; s=Store('store'); "
                       "lock=s.writer(); lock.__enter__(); os._exit(19)")
        self.assertEqual(result.returncode, 19)
        self.assertEqual(self.s.load(), original)
        with self.assertRaises(FileExistsError):
            self.s.bundle()
        # Explicit operator recovery only after the child has exited and log checked.
        (self.s.root / "writer.lock").rmdir()
        self.assertEqual(self.s.bundle(), ev.digest(original))

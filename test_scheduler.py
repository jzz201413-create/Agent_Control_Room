import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import scheduler as s
import evidence as ev


def job(name="one", steps=3, code=0, **changes):
    return dict(dict(id=name, needs=[], adapter="synthetic", argv=[steps, code],
                     timeout=5, units=1, resume=True), **changes)


def make(*jobs, **limits):
    return dict(dict(jobs=list(jobs), budget=2, concurrency=2), **limits)


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temp.name)
        self.output = io.StringIO()
        self.enter = contextlib.ExitStack()
        self.addCleanup(self.enter.close)
        self.enter.enter_context(contextlib.redirect_stdout(self.output))
        self.enter.enter_context(patch("socket.socket", side_effect=AssertionError("network")))

    def supervisor(self, *jobs, **limits):
        raw = ev.canonical(make(*jobs, **limits))
        return s.Supervisor(s.validate(raw), ev.digest(raw))

    def test_console_rejects_whole_overlong_and_non_ascii_lines(self):
        # A valid-looking prefix followed by discarded bytes must never execute.
        commands = s.queue.Queue(16)
        chunks = [b"cancel one" + b" " * 70, b"cancel one\nstatus\r\n",
                  b"x" * 80 + b"\n", b"x" * 81, b"\n",
                  b"cancel one\xff\n", b"cancel one\n",
                  b"cancel one", b""]  # Incomplete final line at EOF is not dispatched.
        with patch.object(s.os, "read", side_effect=chunks):
            s.console(commands)
        self.assertEqual([commands.get_nowait() for _ in range(6)],
                         ["", "status", "x" * 80, "", "", "cancel one"])
        self.assertTrue(commands.empty())

    def test_control_exact_grammar(self):
        sup = self.supervisor(job())
        sup.states["one"] = "queued"
        for line in ("cancel one ", "cancel  one", "cancel\tone", "cancel one;echo bad",
                     "cancel one\n", "start one", ""):
            self.assertFalse(sup.control(line))
            self.assertEqual(sup.states["one"], "queued")
        with patch.object(sup, "record") as record:
            sup.control("cancel one")
        record.assert_called_once_with("one", "cancelled")

    def test_reject_dag(self):
        for jobs in [[job(), job()], [job(needs=["two"])],
                     [job(needs=["two"]), job("two", needs=["one"])],
                     [job(), job("two", needs=["one", "one"])], []]:
            with self.assertRaises(ValueError):
                self.supervisor(*jobs)

    def test_reject_commands_and_types(self):
        for change in [dict(argv=["1;whoami", 0]), dict(argv=[True, 0]),
                       dict(adapter="external"), dict(command="cmd"),
                       dict(resume=1), dict(timeout=0), dict(timeout=31),
                       dict(units=3), dict(pid=1), dict(argv=[1, 9])]:
            with self.assertRaises(ValueError):
                self.supervisor(job(**change))
        for key in ("../escape", "NUL", "com1", "a:b", "C:\\a", "x ", "a.b"):
            with self.assertRaises(ValueError):
                self.supervisor(job(key))
        for limits in [dict(budget=True), dict(concurrency=5), dict(budget=0)]:
            with self.assertRaises(ValueError):
                self.supervisor(job(), **limits)
        with self.assertRaises(ValueError):
            s.validate(b'{"jobs":[],"jobs":[]}')

    def test_lock_collision_and_run_reuse(self):
        sup = self.supervisor(job())
        Path("supervisor.lock").mkdir()
        with self.assertRaises(FileExistsError):
            sup.run()
        Path("supervisor.lock").rmdir()
        sup.root.mkdir()
        with self.assertRaises(FileExistsError):
            sup.run()

    def test_budget_and_concurrency(self):
        for limits in [dict(concurrency=1), dict(budget=1), {}]:
            sup = self.supervisor(job(), job("two"), job("three", needs=["one", "two"]),
                                  **limits)
            self.assertEqual(sup.run(), 0)
            events = ev.replay(sup.store.load())
            live = peak = 0
            for e in events:
                live += {"running": 1, "completed": -1}.get(e["status"], 0)
                peak = max(peak, live)
            self.assertEqual(peak, 1 if limits else 2)
            self.assertEqual([e["task"] for e in events if e["status"] == "running"][-1],
                             "three")
            self.assertEqual(ev.read(sup.root / "one/worker.log"), b"started" + os.linesep.encode()
                             + b"steps 3" + os.linesep.encode())
            self.assertEqual(sup.store.load(ev.digest(sup.store.load())), sup.store.load())

    def test_failure_blocks_dependents(self):
        sup = self.supervisor(job(code=7), job("two", needs=["one"]))
        self.assertEqual(sup.run(), 1)
        self.assertEqual(sup.states, {"one": "failed", "two": "blocked"})
        self.assertIn("exit=7", self.output.getvalue())
        self.assertFalse((sup.root / "two").exists())

    def test_timeout_reaps(self):
        sup = self.supervisor(job(steps=100, timeout=1))
        self.assertEqual(sup.run(), 1)
        self.assertEqual(sup.states["one"], "timeout")
        self.assertFalse(sup.children)
        self.assertTrue((sup.root / "one/stop").is_dir())

    def test_real_pause_resume_cancel(self):
        sup = self.supervisor(job(steps=50), job("two", resume=False, steps=50))
        original = sup.record
        def observe(name, state, code=None):
            original(name, state, code)
            if name == "two" and state == "running":
                self.assertFalse(sup.control("pause two"))
                sup.commands.put("pause one")
            if state == "paused":
                self.assertTrue((sup.root / "one/paused-1").is_dir())
                sup.commands.put("resume one")
            if name == "one" and state == "running" and sup.cycles[name]:
                sup.commands.put("cancel one")
                sup.commands.put("cancel two")
        sup.record = observe
        self.assertEqual(sup.run(), 1)
        self.assertTrue((sup.root / "one/resumed-1").is_dir())
        self.assertEqual(set(sup.states.values()), {"cancelled"})
        self.assertFalse(sup.children)

    def test_no_ack(self):
        sup = self.supervisor(job(steps=30))
        sup.root.mkdir()
        (sup.root / "store-v1").mkdir()
        sup.launch("one")
        try:
            sup.pending["one"] = ("paused", time.monotonic() - 1)
            sup.poll()
            self.assertEqual(sup.states["one"], "unknown")
            self.assertFalse(sup.control("resume one"))
        finally:
            sup.finish("one", "cancelled")

    def test_offline_no_adoption_or_pid_control(self):
        sup = self.supervisor(job())
        sup.record("one", "running")
        raw = sup.store.load()
        (sup.root / "state.json").write_text(json.dumps({"pid": os.getpid(), "cmd": "bad"}))
        with patch("subprocess.Popen", side_effect=AssertionError), \
                patch("os.kill", side_effect=AssertionError):
            other = self.supervisor(job())
            self.assertNotEqual(sup.key, other.key)
            self.assertFalse(other.control("cancel one"))
            self.output.seek(0)
            self.output.truncate()
            s.view(sup.key)
        row = json.loads(self.output.getvalue())["projects"][0]
        self.assertEqual(row["status"], "unknown")
        self.assertEqual(row["updated_at"], ev.replay(raw)[0]["observed_at"])
        self.assertEqual(sup.store.load(), raw)

    def test_failure_during_record_cleans_up(self):
        sup = self.supervisor(job(steps=40))
        with patch.object(sup.store, "project", side_effect=[1, OSError(), OSError()]):
            with self.assertRaises(OSError):
                sup.run()
        self.assertFalse(sup.children)
        self.assertFalse(Path("supervisor.lock").exists())

    def test_hardlink_and_size(self):
        Path("other").write_bytes(b"x" * 16385)
        os.link("other", "jobs.json")
        with self.assertRaises(ValueError):
            s.load_plan()
        Path("other").unlink()
        with self.assertRaises(ValueError):
            s.load_plan()

    def test_cli_digest_and_readonly(self):
        def cli(*args):
            return subprocess.run([sys.executable, "-I", "-S", "-B", s.__file__, *args],
                                  input=b"", capture_output=True, timeout=10)
        self.assertNotEqual(cli().returncode, 0)
        self.assertEqual(cli("init").returncode, 0)
        digest = cli("plan").stdout.splitlines()[-1].decode()
        path = s.HOME / "jobs.json"
        path.write_bytes(ev.canonical(make(job())))
        self.assertNotEqual(cli("run", digest).returncode, 0)
        self.assertFalse(list(s.HOME.glob("run-*")))
        digest = cli("plan").stdout.splitlines()[-1].decode()
        run = cli("run", digest)
        self.assertEqual(run.returncode, 0, run.stderr)
        key = run.stdout.splitlines()[0].decode()
        self.assertIn(b"completed", cli("status", key).stdout)
        self.assertIn(b"steps 3", cli("log", key, "one").stdout)
        self.assertNotEqual(cli("log", key, "../bad").returncode, 0)

    def test_queued_cancel_and_weight(self):
        sup = self.supervisor(job(units=2), job("two"), job("three", needs=["two"]))
        original = sup.dispatch
        def dispatch():
            original()
            if sup.states["two"] == "queued":
                self.assertEqual(set(sup.children), {"one"})
                sup.control("cancel two")
        sup.dispatch = dispatch
        self.assertEqual(sup.run(), 1)
        self.assertEqual(sup.states, dict(one="completed", two="cancelled", three="blocked"))

    def test_worker_isolation_and_foreign_heartbeat(self):
        Path("project_status.json").write_text('{"command":"bad","pid":123}')
        sup = self.supervisor(job())
        with patch("subprocess.Popen", wraps=subprocess.Popen) as spawn:
            self.assertEqual(sup.run(), 0)
        spawn.assert_called_once()
        argv = spawn.call_args.args[0]
        options = spawn.call_args.kwargs
        self.assertEqual(argv[:5], [sys.executable, "-I", "-S", "-B", str(s.WORKER)])
        self.assertIs(options["shell"], False)
        self.assertLessEqual(set(options["env"]), {"SystemRoot"})
        self.assertEqual(options["cwd"], sup.root / "one")

    def test_symlink_manifest_or_windows_home_junction(self):
        Path("other").write_bytes(ev.canonical(make(job())))
        try:
            Path("jobs.json").symlink_to("other")
        except OSError:
            if os.name != "nt":
                raise
            import _winapi
            Path("outside").mkdir()
            _winapi.CreateJunction(str(Path("outside").absolute()), str(s.HOME.absolute()))
            with self.assertRaises(ValueError):
                s.enter()
            return
        with self.assertRaises(ValueError):
            s.load_plan()

    def test_forced_cancel_uses_only_child(self):
        sup = self.supervisor(job(steps=40))
        sup.root.mkdir()
        (sup.root / "store-v1").mkdir()
        sup.launch("one")
        child = sup.children["one"]
        mkdir = Path.mkdir
        def refuse_stop(path, *args, **kwargs):
            if path.name == "stop":
                raise PermissionError()
            return mkdir(path, *args, **kwargs)
        with patch.object(child, "kill", wraps=child.kill) as kill, patch.object(
                Path, "mkdir", refuse_stop):
            sup.control("cancel one")
            kill.assert_called_once()
        self.assertIsNotNone(child.returncode)
        self.assertFalse(sup.children)


"""Offline supervisor. Run with python -I -S -B scheduler.py."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import threading
import time

SOURCE = Path(__file__).absolute().parent
if __name__ == "__main__":
    sys.path.insert(0, str(SOURCE))
import evidence as ev

HOME = Path("scheduler-home")
WORKER = SOURCE / "synthetic_worker.py"
ACTIVE = {"queued", "running", "pausing", "paused", "resuming", "unknown"}
WIRE = {"queued": "waiting", "paused": "waiting", "pausing": "running",
        "resuming": "unknown", "cancelled": "stopped", "blocked": "stopped",
        "timeout": "failed"}


def check(ok):
    if not ok:
        raise ValueError("unsafe path, invalid manifest or unauthorized action")


def number(n, high, low=1):
    return type(n) is int and low <= n <= high


def identifier(name):
    check(type(name) is str and re.fullmatch("[a-z][a-z0-9_-]{0,23}", name))
    ev.leaf(name)
    return name


def validate(data):
    plan = ev.decode(data)
    check(type(plan) is dict and plan.keys() == {"jobs", "budget", "concurrency"})
    check(number(plan["budget"], 16) and number(plan["concurrency"], 4))
    jobs = plan["jobs"]
    check(type(jobs) is list and 1 <= len(jobs) <= 12)
    graph = {}
    for j in jobs:
        check(type(j) is dict and j.keys() ==
              {"id", "needs", "units", "timeout", "adapter", "argv", "resume"})
        name = identifier(j["id"])
        check(name not in graph and type(j["needs"]) is list)
        graph[name] = {identifier(x) for x in j["needs"]}
        check(len(graph[name]) == len(j["needs"]))
        check(number(j["units"], plan["budget"]) and number(j["timeout"], 30))
        args = j["argv"]
        check(j["adapter"] == "synthetic" and type(j["resume"]) is bool
              and type(args) is list and len(args) == 2 and number(args[0], 300)
              and type(args[1]) is int and args[1] in (0, 7))
    done = set()
    while len(done) < len(graph):
        ready = {k for k, deps in graph.items() if deps <= done} - done
        check(ready)
        done.update(ready)
    return plan


def private(path):
    check(ev.guard(path, True))
    if os.name == "posix":
        info = path.stat()
        check(info.st_uid == os.getuid() and not info.st_mode & 0o077)


def trusted_parent():
    cwd = Path.cwd()
    check(not cwd.drive.startswith("\\\\"))
    for parent in (*cwd.parents, cwd):
        check(ev.guard(parent, True))


def enter():
    trusted_parent()
    private(HOME)
    os.chdir(HOME)


def load_plan():
    path = Path("jobs.json")
    raw = ev.read(path, 16384)
    if os.name == "posix":
        check(path.stat().st_uid == os.getuid() and not path.stat().st_mode & 0o022)
    return validate(raw), ev.digest(raw)


def console(commands):
    # Never interpret stdin as a command line. Bound both buffering and backlog.
    buf = bytearray()
    overflow = False
    while True:
        chunk = os.read(0, 128)
        if not chunk:
            return
        for byte in chunk:
            if byte == 10:
                raw = bytes(buf)
                if raw.endswith(b"\r"):
                    raw = raw[:-1]
                try:
                    line = "" if overflow else raw.decode("ascii")
                except UnicodeDecodeError:
                    line = ""
                commands.put(line)
                buf.clear()
                overflow = False
            elif len(buf) < 80:
                buf.append(byte)
            else:
                # Reject the whole line, never execute a truncated prefix.
                overflow = True


class Supervisor:
    def __init__(self, plan, digest):
        self.plan = plan
        self.interrupted = False
        self.digest = digest
        self.key = "run-" + secrets.token_hex(16)
        self.store = ev.Store(self.key)
        self.root = self.store.root
        self.jobs = {j["id"]: j for j in plan["jobs"]}
        self.states = {}
        self.children = {}
        self.deadlines = {}
        self.pending = {}
        self.cycles = dict.fromkeys(self.jobs, 0)
        self.commands = queue.Queue(16)

    def record(self, name, state, code=None):
        self.states[name] = state
        wire = WIRE.get(state, state)
        event = dict(schema_version=1, producer="scheduler", kind="synthetic",
                     task=name, run_id=self.key + "-" + name, event_id=secrets.token_hex(16),
                     observed_at=dt.datetime.now(ev.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     hypothesis="The registered synthetic job exits successfully.",
                     environment=sys.platform, data_version=self.digest, status=wire)
        if wire in ("waiting", "running"):
            event["heartbeat_ttl_seconds"] = 30
        note = state if code is None else f"{state} exit={code}"
        event["failure_reason" if wire == "failed" else "conclusion"] = note
        self.store.emit(event)
        self.store.project()
        print(name, note, flush=True)

    def launch(self, name):
        j = self.jobs[name]
        folder = self.root / name
        folder.mkdir(mode=0o700)
        argv = [sys.executable, "-I", "-S", "-B", str(WORKER),
                *map(str, j["argv"]), str(int(j["resume"])), str(j["timeout"])]
        env = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
        check(ev.guard(WORKER))
        self.deadlines[name] = time.monotonic() + j["timeout"]
        with (folder / "worker.log").open("xb") as log:
            self.children[name] = subprocess.Popen(
                argv, shell=False, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.DEVNULL, close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.record(name, "running")

    def finish(self, name, reason=None):
        child = self.children[name]
        if child.poll() is None:
            check(reason in ("cancelled", "timeout"))
            try:
                (self.root / name / "stop").mkdir()
                child.wait(timeout=0.35)
            except (OSError, subprocess.TimeoutExpired):
                if child.poll() is None:
                    child.kill()
        else:
            reason = None
        code = child.wait()
        del self.children[name]
        self.pending.pop(name, None)
        self.record(name, reason or ("completed" if code == 0 else "failed"), code)

    def control(self, line):
        if line == "status":
            print(self.states, flush=True)
            return
        command = re.fullmatch(r"(pause|resume|cancel) ([a-z][a-z0-9_-]{0,23})", line)
        if command is None:
            return False
        op, name = command.groups()
        state = self.states.get(name)
        if op == "cancel":
            if state == "queued":
                self.record(name, "cancelled")
            elif name in self.children:
                self.finish(name, "cancelled")
            else:
                return False
            return
        if name not in self.children or not self.jobs[name]["resume"]:
            return False
        if op == "pause" and state == "running" and self.cycles[name] < 4:
            self.cycles[name] += 1
            target, change = "paused", "pausing"
        elif op == "resume" and state == "paused":
            target, change = "resumed", "resuming"
        else:
            return False
        n = self.cycles[name]
        (self.root / name / f"{op}-{n}").mkdir()
        self.pending[name] = (target, time.monotonic() + 2)
        self.record(name, change)

    def poll(self):
        for name, child in list(self.children.items()):
            if child.poll() is not None:
                self.finish(name)
            elif time.monotonic() >= self.deadlines[name]:
                self.finish(name, "timeout")
            elif name in self.pending:
                target, until = self.pending[name]
                ack = self.root / name / f"{target}-{self.cycles[name]}"
                if time.monotonic() >= until:
                    del self.pending[name]
                    self.record(name, "unknown")
                elif ev.guard(ack, True):
                    del self.pending[name]
                    self.record(name, "paused" if target == "paused" else "running")

    def dispatch(self):
        for name, j in self.jobs.items():
            if self.interrupted:
                return
            if self.states[name] != "queued":
                continue
            deps = {self.states[k] for k in j["needs"]}
            if deps - ACTIVE - {"completed"}:
                self.record(name, "blocked")
            elif deps <= {"completed"} and len(self.children) < self.plan["concurrency"]:
                used = sum(self.jobs[k]["units"] for k in self.children)
                if used + j["units"] <= self.plan["budget"]:
                    self.launch(name)

    def run(self):
        lock = Path("supervisor.lock")
        lock.mkdir(mode=0o700)
        try:
            self.root.mkdir(mode=0o700)
            (self.root / "store-v1").mkdir()
            print(self.key, flush=True)
            for name in self.jobs:
                self.record(name, "queued")
            while set(self.states.values()) & ACTIVE:
                if self.interrupted:
                    return 130
                self.poll()
                try:
                    line = self.commands.get(timeout=0.04)
                except queue.Empty:
                    pass
                else:
                    if self.control(line) is False:
                        print("rejected", flush=True)
                self.dispatch()
            print(self.store.bundle(), flush=True)
            return int(set(self.states.values()) != {"completed"})
        finally:
            for name in list(self.children):
                try:
                    self.finish(name, "cancelled")
                except Exception:
                    if name in self.children:
                        child = self.children[name]
                        child.kill()
                        child.wait()
            lock.rmdir()


def view(run, job=None):
    check(re.fullmatch("run-[a-f0-9]{32}", run))
    store = ev.Store(run)
    private(store.root)
    if job is not None:
        folder = store.root / identifier(job)
        private(folder)
        print(ascii(ev.read(folder / "worker.log", 4096).decode("ascii")))
        return
    events = ev.replay(store.load())
    # A new observer has no process handles. Never adopt a live claim.
    snapshot = ev.decode(ev.snapshot(events, dt.datetime.now(ev.UTC)))
    for row in snapshot["projects"]:
        if row["status"] in ("running", "waiting", "unknown"):
            row.update(status="unknown", stage="synthetic / unknown",
                       result="No live confirmation. Last record: " + row["result"][:300])
    print(json.dumps(snapshot, ensure_ascii=True))


def main():
    import signal
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="op", required=True)
    subs.add_parser("init")
    subs.add_parser("plan")
    subs.add_parser("run").add_argument("sha256")
    subs.add_parser("status").add_argument("run_id")
    log = subs.add_parser("log")
    log.add_argument("run_id")
    log.add_argument("job")
    args = parser.parse_args()
    if args.op == "init":
        trusted_parent()
        HOME.mkdir(mode=0o700)
        ev.atomic(HOME / "jobs.json", ev.read(SOURCE / "scheduler.example.json"))
        return 0
    enter()
    if args.op in ("status", "log"):
        view(args.run_id, getattr(args, "job", None))
        return 0
    plan, digest = load_plan()
    if args.op == "plan":
        print(ev.canonical(plan).decode("ascii"))
        print(digest)
        return 0
    check(args.sha256 == digest)
    supervisor = Supervisor(plan, digest)
    def interrupt(*_):
        supervisor.interrupted = True
    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    threading.Thread(target=console, args=(supervisor.commands,), daemon=True).start()
    return supervisor.run()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError) as exc:
        sys.exit("refused or interrupted: " + type(exc).__name__)

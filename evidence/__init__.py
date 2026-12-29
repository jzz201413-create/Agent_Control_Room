"""Evidence v1. Local single-writer store in a trusted working directory."""
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

SCHEMA = json.loads(Path(__file__).with_name("event.schema.json").read_text("utf8"))
LIMIT = 4 * 1024 * 1024
EVENT_LIMIT = 16384
INPUT_LIMIT = 512000
ZERO = "0" * 64
LOG = "events.jsonl"
UTC = dt.timezone.utc


def require(ok, message="invalid evidence"):
    if not ok:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate key")
    return result


def decode(data):
    value = json.loads(data.decode("utf8"), object_pairs_hook=unique)
    canonical(value)  # reject non-finite numbers and unpaired surrogates
    return value


def check(value, rule):
    """Only the vocabulary of our fixed schema. Conditions checked in validate."""
    if "enum" in rule:
        require(value in rule["enum"])
    elif "const" in rule:
        require(type(value) is int and value == rule["const"])
    elif rule["type"] == "object":
        require(type(value) is dict and set(rule["required"]) <= value.keys()
                <= rule["properties"].keys(), "invalid fields")
        for key, child in value.items():
            check(child, rule["properties"][key])
    elif rule["type"] == "integer":
        require(type(value) is int and rule["minimum"] <= value <= rule["maximum"])
    elif rule["type"] == "array":
        require(type(value) is list and rule["minItems"] <= len(value) <= rule["maxItems"])
        for item in value:
            check(item, rule["items"])
    else:
        require(rule["type"] == "string" and type(value) is str and value.strip()
                and value.isprintable() and len(value) <= rule.get("maxLength", 360)
                and re.fullmatch(rule.get("pattern", ".*"), value))


def instant(event):
    return dt.datetime.fromisoformat(event["observed_at"][:-1] + "+00:00")


def validate(event):
    check(event, SCHEMA)
    instant(event)
    if event["status"] in ("running", "waiting"):
        require("heartbeat_ttl_seconds" in event)
    if event["status"] == "failed":
        require("failure_reason" in event)
    if "comparison" in event:
        require(all(k in event for k in ("source_provenance", "source_sha256", "commit")),
                "comparison provenance required")
    if "progress" in event:
        require(event["progress"]["current"] <= event["progress"]["total"])


def leaf(name):
    # No input paths from events. Only simple file names, including on Windows.
    require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,110}", name)
            and not name.endswith(".") and not re.fullmatch(
                r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", name.split(".")[0], re.I),
            "unsafe name")
    return Path(name)


def guard(path, directory=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR(info.st_mode) if directory else
                 stat.S_ISREG(info.st_mode) and info.st_nlink == 1), "unsafe file")
    return True


def read(path, limit=INPUT_LIMIT):
    require(guard(path), "missing file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, "size limit")
    return data


def atomic(path, data):
    guard(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def replay(data):
    require(0 < len(data) <= LIMIT and data.endswith(b"\n"), "empty or torn log")
    events, ids, latest = [], set(), {}
    head = ZERO
    for line in data[:-1].split(b"\n"):
        require(0 < len(line) <= EVENT_LIMIT)
        event = decode(line)
        validate(event)
        require(canonical(event) == line and event["sequence"] == len(events) + 1
                and event["previous_sha256"] == head, "invalid chain")
        head = digest(canonical({k: v for k, v in event.items() if k != "sha256"}))
        require(event["sha256"] == head, "hash mismatch")
        require(event["event_id"] not in ids, "duplicate event")
        ids.add(event["event_id"])
        previous = latest.get(event["run_id"])
        if previous:
            require(event["observed_at"] >= previous["observed_at"] and
                    all(previous[k] == event[k] for k in ("producer", "kind", "task")),
                    "inconsistent run")
        latest[event["run_id"]] = event
        events.append(event)
    return events


def snapshot(events, now):
    latest = {e["run_id"]: e for e in events}
    require(len(latest) <= 100, "dashboard project limit")
    rows = []
    for key, e in latest.items():
        status = e["status"]
        age = (now - instant(e)).total_seconds()
        if age < 0 or (status in ("running", "waiting") and age >= e["heartbeat_ttl_seconds"]):
            status = "unknown"
        elif status == "failed":
            status = "stopped"
        result = e.get("failure_reason") or e.get("conclusion", "")
        if "comparison" in e:
            # The asserted revision and source digest are not an authenticity proof.
            result = "[Source: " + e["source_provenance"] + "; not independently authenticated.] " + result
        row = dict(id=key, title=e["task"], group=e["producer"][:60],
                   status=status, status_source="local", updated_at=e["observed_at"],
                   stage=e["kind"] + " / " + e["status"],
                   result=result[:360],
                   next=e.get("counterexample", ""), progress=e.get("progress"))
        if "heartbeat_ttl_seconds" in e:
            row["heartbeat_ttl_seconds"] = e["heartbeat_ttl_seconds"]
        rows.append(row)
    result = canonical(dict(schema_version=1, projects=rows))
    require(len(result) <= INPUT_LIMIT)
    return result


class Store:
    def __init__(self, name):
        self.root = leaf(name)
        self.log = self.root / LOG

    @contextlib.contextmanager
    def writer(self):
        if not guard(self.root, True):
            self.root.mkdir(mode=0o700)
            (self.root / "store-v1").mkdir()
        guard(self.root, True)
        require(guard(self.root / "store-v1", True), "not an evidence store")
        lock = self.root / "writer.lock"
        lock.mkdir()
        try:
            yield
        finally:
            lock.rmdir()

    def load(self, bundle=None):
        require(guard(self.root, True))
        if bundle is None:
            return read(self.log, LIMIT)
        require(re.fullmatch("[0-9a-f]{64}", bundle))
        data = read(self.root / (bundle + ".jsonl"), LIMIT)
        require(digest(data) == bundle, "bundle mismatch")
        return data

    def emit(self, fields):
        require(type(fields) is dict and not fields.keys() &
                {"sequence", "previous_sha256", "sha256"})
        with self.writer():
            exists = guard(self.log)
            data = self.load() if exists else b""
            old = replay(data) if exists else []
            event = dict(fields, sequence=len(old)+1,
                         previous_sha256=old[-1]["sha256"] if old else ZERO)
            event["sha256"] = digest(canonical(event))
            updated = data + canonical(event) + b"\n"
            replay(updated)
            atomic(self.log, updated)
            return event["sha256"]

    def bundle(self):
        with self.writer():
            data = self.load()
            replay(data)
            key = digest(data)
            path = self.root / (key + ".jsonl")
            if guard(path):
                require(self.load(key) == data)
            else:
                atomic(path, data)
            return key

    def project(self, bundle=None, now=None):
        with self.writer():
            events = replay(self.load(bundle))
            atomic(self.root / "project_status.json", snapshot(events, now or dt.datetime.now(UTC)))
            return len(events)

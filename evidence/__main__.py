import argparse
from pathlib import Path
from . import Store, decode, digest, leaf, read, replay, require
from .adapters import adapt


def main():
    parser = argparse.ArgumentParser(description="Offline evidence v1")
    parser.add_argument("--store", default="evidence-store")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("emit").add_argument("file")
    p = sub.add_parser("import")
    p.add_argument("source", choices=["market", "course"])
    for name in ("file", "run_id", "event_id", "observed_at"):
        p.add_argument(name)
    for name in ("verify", "project-snapshot"):
        p = sub.add_parser(name)
        p.add_argument("--bundle")
        if name == "verify":
            p.add_argument("--expect", help="expected SHA256 of the complete JSONL")
    sub.add_parser("bundle")
    sub.add_parser("demo")
    a = parser.parse_args()
    try:
        store = Store(a.store)
        if a.action == "emit":
            print(store.emit(decode(read(leaf(a.file)))))
        elif a.action == "import":
            print(store.emit(adapt(a.source, read(leaf(a.file)), a.run_id, a.event_id, a.observed_at)))
        elif a.action == "verify":
            data = store.load(a.bundle)
            events = replay(data)
            require(a.expect is None or digest(data) == a.expect)
            print(len(events), digest(data))
        elif a.action == "bundle":
            print(store.bundle())
        elif a.action == "project-snapshot":
            print(store.project(a.bundle))
        else:
            require(not store.root.exists(), "demo requires new directory")
            for name, second in (("market", "51"), ("course", "58")):
                raw = read(Path(__file__).with_name(name + ".json"))
                store.emit(adapt(name, raw, name, name+"-1", "2026-12-29T18:00:"+second+"Z",
                                 provenance="bundled_synthetic"))
            key = store.bundle()
            print(store.project(key), key)
    except (ValueError, OSError, TypeError, KeyError, RecursionError, OverflowError):
        parser.exit(1, "Evidence rejected. Check schema, input, chain, store and writer lock.\n")


if __name__ == "__main__":
    main()

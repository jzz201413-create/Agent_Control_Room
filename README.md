# Agent Control Room

A local-first project and task status board for multi-agent AI assistants, bots and human operators. Intended for workflows involving products such as Dot or Grok bots, without claiming direct integration with those products. See project status, measurable progress, recent results and next steps in one page. Animated cards indicate **fresh producer heartbeats**, not actual CPU work, trustworthy research results, or a successful outcome.

[中文说明](README.zh-CN.md) · [Status schema](schema/status.schema.json)

![Synthetic demo](examples/demo.png)

*Illustrative ten-task synthetic snapshot; the resource figures shown are synthetic, not telemetry from a real workstation.*

## Quick start

Python 3.10+; no third-party dependencies, server, or account. Clone the repository, then:

```bash
python dashboard.py --demo --output dashboard.html
```

Open `dashboard.html` in a browser. The demo displays synthetic examples only. Press Ctrl+C to stop the renderer. A stopped or stalled renderer causes active cards to become unknown.

For your own projects, atomically write `project_status.json` according to the schema, then run:
```bash
python dashboard.py --input project_status.json --output dashboard.html --lang en
```

Windows PowerShell: use `py -3 dashboard.py --demo`, then `Start-Process .\dashboard.html`.
Linux: use `python3 dashboard.py --demo`, then open the file from your desktop (e.g. `xdg-open dashboard.html`). No network listener is created. On Linux and Windows, the same renderer, schema and heartbeat logic work. Optional `--resources` displays disk availability and logical CPU count; memory/load may be unknown on Windows. It never scans unrelated processes. For a dedicated process, its own trusted supervisor can emit a heartbeat only after positively verifying its status; do not blindly refresh timestamps.

## Multi-agent connection model

Each assistant, worker or supervisor can supply verified task reports to a trusted local aggregator using the versioned JSON schema. The aggregator writes one atomic snapshot; the dashboard visualizes the state without assuming a specific vendor. No Dot, Grok or other vendor-specific adapter is built in yet. The current MVP registers and monitors tasks; it does not directly control external products or terminate arbitrary processes. Future adapters may add explicit, authorized start/stop commands for their own jobs, with audit logs and identity checks.

## Integration

- Use a producer-controlled JSON file (example: `examples/project_status.json`).
- Write via `dashboard.atomic_write(path, json.dumps(snapshot))` or another atomic same-directory replacement. Input is data, not code; it is not executed.
- Timestamp each project only when the producer verifies actual state. Active running/waiting timestamps require UTC offset and TTL ≤360s. Missing/invalid/expired status becomes unknown. Completed/stopped are retained as historical reports, not current claims.
- Supply progress only when a measured current and total exist.
- A dashboard is not an agent controller: it never launches or terminates tasks, runs shell commands from profiles, fetches URLs or discovers credentials. It trusts producers, not proofs of process activity. Review input before sharing output: project stage, result and next steps are visible.
- Optional render-only Linux user systemd example: see `examples/agent-control-room.service`; adjust paths, do not enable automatically.

## Tests

```bash
python -m unittest discover -v
```

MIT license. Contributions and reproducible bug reports welcome. This is a monitoring tool, not investment advice or proof of AI productivity.

The refreshed layout separates verified running tasks from history and other tasks. If a heartbeat or renderer expires, cards automatically move out of the active section. The dashboard remains read-only and provider-agnostic.

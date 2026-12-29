#!/usr/bin/env python3
"""Read-only, local multi-agent task status dashboard; standard library only."""
import argparse
import datetime as dt
import html
import json
import math
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

STATES = ("running", "waiting", "completed", "stopped", "unknown")
COLORS = dict(zip(STATES, ("#4ee6a6", "#f6c76d", "#79b7ff", "#ea899a", "#93a0b6")))
LABELS = {
    "en": dict(zip(STATES, ("Running", "Waiting", "Completed", "Stopped", "Unknown"))),
    "zh": dict(zip(STATES, ("运行中", "等待", "完成", "已停止", "未知"))),
}
SOURCES = {"agent", "local", "manual", "service"}
MAX_BYTES = 512000

def now():
    return dt.datetime.now(dt.timezone.utc)

def stamp(value):
    try:
        x = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return x if x.tzinfo else None
    except (AttributeError, ValueError, TypeError):
        return None

def string(value, maximum=360):
    return value[:maximum] if isinstance(value, str) else ""

def h(value):
    return html.escape(str(value), quote=True)

def read_snapshot(path):
    try:
        with path.open("rb") as f:
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return None
        obj = json.loads(data.decode("utf-8-sig"))
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None

def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".rcr-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def valid_progress(p):
    if not isinstance(p, dict):
        return None
    a, b = p.get("current"), p.get("total")
    if (type(a) not in (int, float) or type(b) not in (int, float)
            or not 0 <= a <= b or not 0 < b < 1e12):
        return None
    unit = string(p.get("unit"), 42)
    return (a, b, unit) if unit else None

def normalize(snapshot, t):
    if (not isinstance(snapshot, dict) or type(snapshot.get("schema_version")) is not int
            or snapshot["schema_version"] != 1 or not isinstance(snapshot.get("projects"), list)):
        return [], "INVALID_OR_MISSING_SNAPSHOT"
    if len(snapshot["projects"]) > 100:
        return [], "TOO_MANY_PROJECTS"
    rows, duplicates = {}, set()
    for item in snapshot["projects"]:
        if not isinstance(item, dict):
            continue
        key = item.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
            continue
        if key in rows:
            duplicates.add(key)
        status = item.get("status")
        source = item.get("status_source")
        updated = stamp(item.get("updated_at"))
        ttl = item.get("heartbeat_ttl_seconds")
        expiry, note = None, ""
        if (not isinstance(status, str) or status not in STATES
                or not isinstance(source, str) or source not in SOURCES
                or updated is None or (updated-t).total_seconds() > 30):
            status, note = "unknown", "UNVERIFIED_STATUS"
        elif status in ("running", "waiting"):
            if type(ttl) is not int or not 1 <= ttl <= 360:
                status, note = "unknown", "INVALID_TTL"
            else:
                expiry = updated.timestamp() + ttl
                if t.timestamp() >= expiry:
                    status, note = "unknown", "EXPIRED_HEARTBEAT"
        rows[key] = dict(id=key, title=string(item.get("title"), 90) or key,
                         group=string(item.get("group"), 60),
                         status=status, source=source if isinstance(source,str) and source in SOURCES else "unknown",
                         updated=updated.isoformat(timespec="seconds") if updated else "",
                         expiry=expiry, note=note, stage=string(item.get("stage")),
                         next=string(item.get("next")), result=string(item.get("result")),
                         progress=valid_progress(item.get("progress")))
    for key in duplicates:
        rows[key].update(status="unknown", note="DUPLICATE_ID", expiry=None)
    return sorted(rows.values(), key=lambda p:(STATES.index(p["status"]), p["group"], p["id"])), ""

def resources(directory):
    """Opt-in disk/CPU count; Linux memory/load optional, no process scanning."""
    try:
        d = shutil.disk_usage(directory)
        disk = (d.free, d.total)
    except OSError:
        disk = None
    mem = load = None
    try:
        data = {}
        with Path("/proc/meminfo").open() as f:
            for line in f:
                key, rest = line.split(":", 1)
                data[key] = int(rest.split()[0])*1024
        mem = data["MemAvailable"], data["MemTotal"]
    except (OSError, ValueError, KeyError, IndexError):
        pass
    try:
        load = os.getloadavg()[0]
    except (AttributeError, OSError):
        pass
    return {"disk": disk, "mem": mem, "load": load, "cpus": os.cpu_count()}

def render(cards, error, t, lang="en", interval=2, demo=False, info=None):
    zh = lang == "zh"
    tr = lambda en, cn: cn if zh else en
    labels = LABELS[lang]
    css = CSS
    cards_html = []
    pills = "".join(f'<span class="pill" data-kind="{s}"><i style="background:{COLORS[s]}"></i>{labels[s]} <b>{sum(p["status"]==s for p in cards)}</b></span>' for s in STATES)
    for p in cards:
        state = p["status"]
        progress = ""
        if p["progress"]:
            a,b,u = p["progress"]
            progress = f'<div class="pdesc">{h(u)} <b>{a:g}/{b:g}</b></div><div class="bar"><div style="width:{100*a/b:.2f}%"></div></div>'
        elif state == "running":
            progress = f'<div class="pdesc">{tr("No measured total","无已核验总量")}</div>'
        cards_html.append(f"""<article class="card {state} {'live' if state=='running' else ''}" data-status="{state}" data-expires="{p['expiry'] or 0:.3f}" style="--accent:{COLORS[state]}">
        <div class="cardhead"><div class="group">{h(p['group'])}</div><div class="status"><span class="dot"></span><span class="statuslabel">{labels[state]}</span></div></div>
        <h2>{h(p['title'])}</h2><p class="stage">{h(p['stage'])}</p>{progress}
        <div class="detail"><span>{tr('Result','结果')}</span> {h(p['result'] or '—')}</div><div class="detail"><span>{tr('Next','下一步')}</span> {h(p['next'] or '—')}</div>
        <div class="note">{h(p['note'])}</div><footer>{h(p['source'])} · {h(p['updated'] or '—')}</footer></article>""")
    banner = f'<div class="demobanner">{tr("DEMONSTRATION · synthetic projects only","演示模式 · 全部为合成项目")}</div>' if demo else ""
    if error:
        banner += f'<div class="demobanner">{h(error)} · {tr("No verified project state","无已核验项目状态")}</div>'
    resource_html = ""
    if info is not None:
        def meter(label, v):
            if not v or not v[1]:
                return f'<div class="resource">{label} <b>{tr("Unknown","未知")}</b></div>'
            a,b = v
            return f'<div class="resource">{label}<b>{a/2**30:.1f}/{b/2**30:.1f} GiB {tr("free","可用")}</b><div class="rbar"><div style="width:{100*(1-a/b):.1f}%"></div></div></div>'
        load = "Unknown" if info["load"] is None else f'{info["load"]:.2f}'
        resource_html = f'<div class="resources">{meter(tr("Disk","磁盘"),info["disk"])}{meter(tr("Memory","内存"),info["mem"])}<div class="resource">{tr("Load / logical CPUs","负载 / 逻辑核")} <b>{load} / {info["cpus"] or "?"}</b></div></div>'
    # JavaScript uses only constant translation and numbers, not untrusted input.
    expiry_message = json.dumps(tr("Unknown · expired","未知 · 已过期"))
    stale_ms = max(6000, int(interval*3000))
    js = f"""<script>const stamp={t.timestamp()*1000:.0f},ttl={stale_ms};function check(){{
    const now=Date.now(),stale=now-stamp>ttl;
    if(stale)document.getElementById("stale").style.display="block";
    document.querySelectorAll('.card[data-status="running"],.card[data-status="waiting"]').forEach(c=>{{
    if(stale||now>=Number(c.dataset.expires)*1000){{
    c.classList.remove("live","running","waiting");c.classList.add("unknown");c.dataset.status="unknown";
    c.style.setProperty("--accent","#93a0b6");c.querySelector(".statuslabel").textContent={expiry_message};}}
    }});
    document.querySelectorAll(".pill[data-kind]").forEach(p=>p.querySelector("b").textContent=document.querySelectorAll('.card[data-status="'+p.dataset.kind+'"]').length);
    }}check();setInterval(check,500);</script>"""
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="{interval}"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>Agent Control Room</title><style>{css}</style></head><body>
    <header><div><div class="eyebrow">AGENT CONTROL ROOM</div><h1>{tr("Agent Control Room","多智能体总控台")}</h1></div><div class="clock">{tr("Local renderer","本机渲染")}<br><b>{h(t.astimezone().strftime("%Y-%m-%d %H:%M:%S"))}</b><br>{tr("Heartbeat validity ≤ 6 minutes","心跳有效期 ≤ 6 分钟")}</div></header>
    {banner}<div id="stale" class="warning">{tr("Renderer stale. Live states are no longer verified.","本机渲染器过期；活动状态不可核验。")}</div><div class="summary">{pills}</div>{resource_html}
    <main class="grid">{''.join(cards_html)}</main><div class="bottom">{tr("Running means an unexpired producer heartbeat, not proof of CPU use or successful research. No measured total means no progress percentage. Local files only.","运行表示未过期的生产者心跳，并非CPU消耗或研究成功的证明。无总量则不显示百分比。仅本地文件。")}</div>{js}</body></html>"""

def demo_snapshot(t):
    def project(id,title,group,status,stage,result,next_,offset=0,progress=None):
        return dict(id=id,title=title,group=group,status=status,status_source="manual",
                    updated_at=(t-dt.timedelta(seconds=offset)).isoformat(),
                    heartbeat_ttl_seconds=60,stage=stage,result=result,next=next_,progress=progress)
    return {"schema_version":1,"projects":[
        project("simulation","Synthetic agent worker","Agent A","running","Processing synthetic records","24 synthetic records checked","Check remaining records",progress={"current":24,"total":40,"unit":"records"}),
        project("review","Example review agent","Agent B","waiting","Awaiting mock review","Draft ready","Review checklist"),
        project("tests","Demo test agent","Agent C","completed","Synthetic checks complete","12 mock tests passed","Archive example"),
        project("paused","Example data worker","Agent D","stopped","Stopped by demo operator","No collection running","Await approval"),
        project("stale","Expired agent heartbeat","Agent E","running","Old producer message","No verified new state","Verify producer",offset=180),
    ]}

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input",type=Path,default=Path("project_status.json"))
    ap.add_argument("--output",type=Path,default=Path("dashboard.html"))
    ap.add_argument("--lang",choices=LABELS,default="en")
    ap.add_argument("--interval",type=int,choices=range(1,11),default=2)
    ap.add_argument("--demo",action="store_true",help="Render explicitly labelled synthetic tasks")
    ap.add_argument("--once",action="store_true")
    ap.add_argument("--resources",action="store_true",help="Opt-in local system resource summary")
    args=ap.parse_args(argv)
    if args.input.resolve()==args.output.resolve():
        ap.error("input and output must differ")
    try:
        while True:
            t=now()
            cards,error=normalize(demo_snapshot(t) if args.demo else read_snapshot(args.input),t)
            try:
                atomic_write(args.output,render(cards,error,t,args.lang,args.interval,args.demo,resources(args.output.parent) if args.resources else None))
            except PermissionError:
                # Windows browser/antivirus can temporarily lock an output file.
                if args.once: raise
            if args.once: return
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return

# CSS is injected below as an independent bundled static style.
CSS = """
 :root{color-scheme:dark;font-family:"Noto Sans CJK SC","Microsoft YaHei","DejaVu Sans",sans-serif;background:#0a1424;color:#eaf0fb}*{box-sizing:border-box}
 body{margin:0;padding:20px 26px;background:radial-gradient(ellipse at 10% 0%,#152c4a 0,#0a1424 44%);min-height:100vh}
 header{display:flex;justify-content:space-between;gap:18px;align-items:flex-end;border-bottom:1px solid #2c4159;padding-bottom:13px}
 .eyebrow{font-size:12px;letter-spacing:2.5px;color:#76c9ee;margin-bottom:5px}h1{font-size:27px;margin:0;font-weight:700;letter-spacing:.4px}.clock{text-align:right;color:#b4c9e1;font-size:13px}.clock b{font-size:21px;color:#fff}
 .summary{display:flex;flex-wrap:wrap;gap:9px;margin:12px 0}.pill{padding:6px 10px;border-radius:20px;border:1px solid #32465d;font-size:13px;color:#c3d2e7;background:#152237}.pill i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}.pill b{font-size:15px;color:#fff}
 .resources{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px;margin-bottom:14px}.resource{border:1px solid #2a415a;border-radius:10px;background:#142539;padding:9px 12px;color:#b4c8df;font-size:12px}.resource b{float:right;color:#fff;font-size:13px}.rbar{height:5px;margin-top:7px;background:#263c54;border-radius:5px}.rbar div{height:100%;background:#5ba9e7;border-radius:5px}
 .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}.card{border:1px solid #2e425b;border-top:3px solid var(--accent);background:#132237;border-radius:12px;padding:12px 14px;min-height:181px;box-shadow:0 3px 12px #07101d55;position:relative}
 .cardhead{display:flex;align-items:center;justify-content:space-between;gap:6px}.group{font-size:11px;color:#8fa8c8;text-transform:uppercase;letter-spacing:.4px}.status{border:1px solid var(--accent);border-radius:10px;padding:3px 7px;font-size:11px;display:flex;align-items:center;color:var(--accent);gap:6px;white-space:nowrap}
 .dot{width:7px;height:7px;background:var(--accent);border-radius:50%;display:inline-block}.live .dot{background:none;border:1.8px solid #4ee6a655;border-top-color:#4ee6a6;width:12px;height:12px;animation:spin 1s linear infinite}.live{box-shadow:0 0 15px #4ee6a622;animation:pulse 2s ease-in-out infinite}
 @keyframes spin{to{transform:rotate(360deg)}}@keyframes pulse{50%{border-left-color:#4ee6a688;box-shadow:0 0 20px #4ee6a63b}}
 h2{font-size:17px;line-height:1.2;margin:10px 0 5px;word-break:break-word}.stage{font-size:13px;line-height:1.45;color:#e4eefc;margin:0 0 7px;overflow-wrap:anywhere}

 .detail{font-size:11.5px;line-height:1.5;margin:4px 0;color:#bfd0e4;overflow-wrap:anywhere}.detail span{color:#80bde3;font-weight:600}.note{font-size:10.4px;color:#f0c37b;line-height:1.4;margin:5px 0}.pdesc{font-size:11px;color:#a6bdcf;margin:5px 0}.pdesc b{float:right;color:#e8f4ff}.bar{height:5px;background:#27394c;border-radius:4px;margin-bottom:5px}.bar div{height:100%;background:var(--accent);border-radius:4px}
 footer{border-top:1px solid #2d435c;padding-top:7px;margin-top:7px;font-size:10px;color:#8ea8bf}.bottom{font-size:11px;color:#91a6be;margin-top:14px;line-height:1.4}.warning{background:#492f38;color:#ffd0da;padding:8px 12px;border-radius:8px;margin:10px 0;display:none}
 @media(max-width:720px){body{padding:12px}.resources{grid-template-columns:1fr}.grid{grid-template-columns:1fr}header{align-items:flex-start}.clock b{font-size:16px}}
 @media(prefers-reduced-motion:reduce){.live,.live .dot{animation:none}}
 .demobanner{padding:10px 14px;border-radius:8px;background:#34324f;color:#f6dbab;margin:10px 0;font-weight:bold}"""
if __name__ == "__main__":
    main()

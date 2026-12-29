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
    active_html, history_html = [], []
    pills = "".join(f'<div class="pill" data-kind="{s}" style="--accent:{COLORS[s]}"><div><i></i>{labels[s]}</div><b>{sum(p["status"]==s for p in cards)}</b></div>' for s in STATES)
    for p in cards:
        state = p["status"]
        progress = ""
        if p["progress"]:
            a,b,u = p["progress"]
            progress = f'<div class="pdesc">{h(u)} <b>{a:g}/{b:g}</b></div><div class="bar" role="progressbar" aria-valuenow="{100*a/b:.2f}" aria-valuemin="0" aria-valuemax="100"><div style="width:{100*a/b:.2f}%"></div></div>'
        elif state == "running":
            progress = f'<div class="pdesc indeterminate">{tr("No measured total","无已核验总量")}</div>'
        note=f'<div class="note">{h(p["note"])}</div>' if p["note"] else ""
        card = f"""<article class="card {state} {'live' if state=='running' else ''}" data-status="{state}" data-expires="{p['expiry'] or 0:.3f}" style="--accent:{COLORS[state]}">
        <div class="cardhead"><div class="group">{h(p['group'])}</div><div class="status"><span class="dot"></span><span class="statuslabel">{labels[state]}</span><span class="spinner" aria-hidden="true"></span></div></div>
        <h2>{h(p['title'])}</h2><p class="stage"><span>{tr("Stage","当前阶段")}</span> {h(p['stage'])}</p>{progress}
        <div class="details"><div class="detail"><span class="icon" aria-hidden="true">✓</span><strong>{tr('Result','结果')}</strong><div>{h(p['result'] or '—')}</div></div>
        <div class="detail"><span class="icon" aria-hidden="true">→</span><strong>{tr('Next','下一步')}</strong><div>{h(p['next'] or '—')}</div></div>{note}</div>
        <footer>{h(p['source'])}<br><time>{h(p['updated'] or '—')}</time></footer></article>"""
        (active_html if state=="running" else history_html).append(card)
    banner = f'<div class="demobanner">{tr("DEMONSTRATION · synthetic projects only","演示模式 · 全部为合成项目")}</div>' if demo else ""
    if error:
        banner += f'<div class="demobanner">{h(error)} · {tr("No verified project state","无已核验项目状态")}</div>'
    resource_html = ""
    if info is not None:
        def meter(label, v):
            if not v or not v[1]:
                return f'<div class="resource"><div class="resource-label">{label}<b>{tr("Unknown","未知")}</b></div><small>{tr("Not available","暂无数据")}</small></div>'
            a,b=v
            pct=max(0,min(100,100*(1-a/b)))
            return f'<div class="resource"><div class="resource-label">{label}<b>{pct:.0f}% {tr("used","已用")}</b></div><div class="rbar"><div style="width:{pct:.1f}%"></div></div><small>{a/2**30:.1f}/{b/2**30:.1f} GiB {tr("free","可用")}</small></div>'
        load=info["load"]; cpus=info["cpus"]
        load_label=tr("Unknown","未知") if load is None else f"{load:.2f} / {cpus or '?'}"
        load_bar=f'<div class="rbar"><div style="width:{max(0,min(100,100*load/cpus)):.1f}%"></div></div>' if load is not None and cpus else ""
        resource_html=f'<div class="resources">{meter(tr("Memory","内存"),info["mem"])}{meter(tr("Disk","磁盘"),info["disk"])}<div class="resource"><div class="resource-label">{tr("Load","系统负载")}<b>{load_label}</b></div>{load_bar}<small>{tr("1-min load · not CPU utilization","1分钟负载 · 不是CPU占用率")}</small></div></div>'
    expiry_message=json.dumps(tr("Unknown · expired","未知 · 已过期"))
    running_text=json.dumps(tr(" running"," 个运行中"))
    history_text=json.dumps(tr(" tasks"," 个"))
    stale_ms=max(6000,int(interval*3000))
    js=f"""<script>const stamp={t.timestamp()*1000:.0f},ttl={stale_ms};function check(){{
    const now=Date.now(),stale=now-stamp>ttl;
    const active=document.getElementById("active-grid"),history=document.getElementById("history-grid");
    if(stale){{document.getElementById("stale").style.display="block";document.querySelector(".clock i").style.background="#93a0b6";}}
    document.querySelectorAll('.card[data-status="running"],.card[data-status="waiting"]').forEach(c=>{{
    if(stale||now>=Number(c.dataset.expires)*1000){{
    c.classList.remove("live","running","waiting");c.classList.add("unknown");c.dataset.status="unknown";
    c.style.setProperty("--accent","#93a0b6");c.querySelector(".statuslabel").textContent={expiry_message};
    if(c.parentElement===active)history.appendChild(c);}}
    }});
    document.querySelectorAll(".pill[data-kind]").forEach(p=>p.querySelector("b").textContent=document.querySelectorAll('.card[data-status="'+p.dataset.kind+'"]').length);
    const n=active.querySelectorAll(".card").length,m=history.querySelectorAll(".card").length;
    document.getElementById("active-count").textContent=n+{running_text};document.getElementById("history-count").textContent=m+{history_text};
    document.getElementById("no-active").hidden=n>0;
    }}check();setInterval(check,500);</script>"""
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="{interval}"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>Agent Control Room</title><style>{CSS}</style></head><body>
    <header><div class="brand"><div class="mark" aria-hidden="true"></div><h1>{tr("Agent Control Room","多智能体总控台")}</h1><div class="brand-sub">{tr("Local-first task observability","本地任务状态与进程监控")}</div></div><div class="clock"><i></i>{tr("Local render","本机渲染")} <b>{h(t.astimezone().strftime("%Y-%m-%d %H:%M:%S"))}</b><br>{tr("Heartbeat validity ≤ 6 minutes","心跳有效期 ≤ 6 分钟")}</div></header>
    {banner}<div id="stale" class="warning">{tr("Renderer stale. Live states are no longer verified.","本机渲染器过期；活动状态不可核验。")}</div><div class="topmetrics {'no-resource' if info is None else ''}"><div class="summary">{pills}</div>{resource_html}</div>
    <main><section class="section active"><div class="section-head"><h2>{tr("Active tasks","活跃任务")}</h2><span class="section-count" id="active-count">{len(active_html)}{tr(" running"," 个运行中")}</span></div><div class="grid" id="active-grid">{''.join(active_html)}<div class="empty" id="no-active" {'hidden' if active_html else ''}>{tr("No verified running tasks.","暂无经核验的运行任务。")}</div></div></section>
    <section class="section archive"><div class="section-head"><h2>{tr("History & other tasks","历史与其他任务")}</h2><span class="section-count" id="history-count">{len(history_html)}{tr(" tasks"," 个")}</span></div><div class="grid" id="history-grid">{''.join(history_html)}</div></section></main>
    <div class="bottom">{tr("Running means an unexpired producer heartbeat, not proof of CPU use or successful research. No measured total means no progress percentage. Local files only.","运行表示未过期的生产者心跳，并非CPU消耗或研究成功的证明。无总量则不显示百分比。仅本地文件。")}</div>{js}</body></html>"""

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
 :root{color-scheme:dark;font-family:"Noto Sans CJK SC","Microsoft YaHei","DejaVu Sans",sans-serif;background:#0b141f;color:#eaf2fb;--line:#2c414d;--muted:#9cafbf;--teal:#39dfbf}*{box-sizing:border-box}body{margin:0;padding:20px 26px 26px;background:radial-gradient(ellipse at 20% 8%,#153040 0%,#0b141f 48%);min-height:100vh}
 header{display:flex;justify-content:space-between;gap:20px;align-items:center;border-bottom:1px solid var(--line);padding-bottom:16px}.brand{display:flex;align-items:center;gap:14px;min-width:0}.mark{width:33px;height:26px;position:relative;flex:none}.mark:before,.mark:after{content:"";position:absolute;height:24px;width:12px;border-radius:3px;transform:skewX(-28deg);left:4px;top:0;background:linear-gradient(140deg,#b7fff1,#13c6a7)}.mark:after{left:18px;opacity:.36;background:#8daebc}h1{font-size:27px;line-height:1.2;margin:0;font-weight:750;letter-spacing:.15px}.brand-sub{border-left:1px solid #47616b;padding-left:14px;font-size:13px;color:#b8cad5;white-space:nowrap}.clock{text-align:right;color:#a8bbca;font-size:12px;line-height:1.5;font-variant-numeric:tabular-nums}.clock b{font-size:17px;color:#eef9fa;font-weight:650}.clock i{display:inline-block;width:8px;height:8px;background:var(--teal);border-radius:50%;margin-right:6px}
 .topmetrics{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:18px;margin:15px 0 20px}.summary{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:9px}.pill{border:1px solid #344a56;border-radius:10px;background:linear-gradient(145deg,#182b36,#13222d);padding:9px 13px;color:#d6e3e9;font-size:12px;min-width:0}.pill[data-kind="running"]{border-color:#347e74;background:linear-gradient(135deg,#123d40,#153139)}.pill div{display:flex;align-items:center;gap:7px;white-space:nowrap}.pill i{display:inline-block;background:var(--accent);width:9px;height:9px;border-radius:50%;flex:none}.pill b{display:block;margin:2px 0 0 16px;font-size:24px;line-height:1.12;font-variant-numeric:tabular-nums;font-weight:700;color:#f1f7fa}
 .resources{display:grid;grid-template-columns:1fr 1fr 1fr;gap:9px;border-left:1px solid #304753;padding-left:18px}.resource{border:1px solid #344a56;border-radius:10px;background:linear-gradient(145deg,#182b36,#13222d);padding:9px 13px;min-width:0;color:#d2e0e7;font-size:12px}.resource-label{display:flex;justify-content:space-between;gap:5px;align-items:baseline;font-weight:650}.resource b{color:#f0f8fa;font-size:12px;font-weight:650;white-space:nowrap}.resource small{display:block;margin-top:5px;color:#9cb1be;font-size:10px;overflow-wrap:anywhere}.rbar{height:7px;margin-top:7px;background:#2d4854;border-radius:8px;overflow:hidden}.rbar div{height:100%;background:linear-gradient(90deg,#2aa9aa,#3fe0ba);border-radius:8px}
 .section{margin:0 0 22px}.section-head{display:flex;align-items:center;gap:11px;padding:13px 0 11px;border-top:1px solid #2b414e}.section-head:before{content:"";width:5px;height:24px;border-radius:3px;background:#677c8b}.section.active .section-head:before{background:#3fe0be;box-shadow:0 0 12px #3fe0be60}.section-head h2{margin:0;font-size:20px;line-height:1.2}.section-count{font-size:13px;color:#adc1ce}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px}.card{border:1px solid #344953;background:linear-gradient(145deg,#152530,#13202c);border-radius:12px;padding:13px 14px 10px;min-height:185px;display:flex;flex-direction:column;min-width:0;position:relative;box-shadow:0 4px 16px #030b122a}.card.live{background:linear-gradient(145deg,#15343b,#12252f);border:1.5px solid #42dcb9;box-shadow:0 0 12px #26c5aa25;animation:activeGlow 2s ease-in-out infinite}.cardhead{display:flex;align-items:flex-start;justify-content:space-between;gap:6px}.group{font-size:11px;color:#c0d6e2;font-weight:550;line-height:1.3;background:#253d4b;border:1px solid #426371;border-radius:6px;padding:3px 7px;max-width:62%;overflow-wrap:anywhere}.status{font-size:12px;font-weight:650;display:flex;align-items:center;color:var(--accent);gap:6px;white-space:nowrap;line-height:1.6}.dot{width:9px;height:9px;background:var(--accent);border-radius:50%;display:inline-block;flex:none}.spinner{display:none}.live .spinner{display:inline-block;width:18px;height:18px;border:2px dotted #74e8d0;border-right-color:transparent;border-radius:50%;animation:spin 1.2s linear infinite;margin-left:3px}.live .dot{animation:dotPulse 1.5s ease-in-out infinite}@keyframes spin{to{transform:rotate(360deg)}}@keyframes dotPulse{50%{opacity:.55}}@keyframes activeGlow{50%{box-shadow:0 0 16px #26c5aa50}}
 .card h2{font-size:17px;line-height:1.35;margin:10px 0 5px;overflow-wrap:anywhere;letter-spacing:.08px}.stage{font-size:12.5px;line-height:1.5;color:#e0edf4;margin:0 0 7px;overflow-wrap:anywhere}.stage span{color:#a3bac8;font-size:11.5px;font-weight:600}.pdesc{font-size:11px;color:#a9c6d3;margin:5px 0}.pdesc b{float:right;color:#eef7f7;font-variant-numeric:tabular-nums}.bar{height:7px;background:#314b58;border-radius:8px;margin-bottom:7px;overflow:hidden}.bar div{height:100%;background:var(--accent);border-radius:8px}.indeterminate{color:#b9dcd8;border-left:2px solid var(--accent);padding-left:7px}
 .details{border-top:1px solid #2e4855;padding-top:6px;margin-top:3px;flex:1}.detail{display:grid;grid-template-columns:15px 42px 1fr;gap:4px;font-size:11.5px;line-height:1.55;margin:4px 0;color:#d4e1e9;overflow-wrap:anywhere}.detail strong{font-size:11px;color:#e1eaf0;font-weight:650;white-space:nowrap}.icon{color:#9fc5cf;font-size:15px;line-height:1.15;font-weight:700}.live .icon{color:#5fe6ca}.note{font-size:10.5px;color:#e9c484;line-height:1.4;margin:6px 0}.card footer{border-top:1px solid #304955;padding-top:7px;margin-top:8px;font-size:10px;color:#a0b8c5;line-height:1.5;overflow-wrap:anywhere}.card footer time{font-variant-numeric:tabular-nums}.empty[hidden]{display:none!important}.empty{font-size:13px;color:#9eb7c6;border:1px dashed #385361;border-radius:10px;padding:17px;grid-column:1/-1;background:#132330}.bottom{font-size:11px;color:#9aafbc;margin-top:14px;line-height:1.6;border-top:1px solid #2e414b;padding-top:11px}.warning{background:#492f38;color:#ffd0da;padding:8px 12px;border-radius:8px;margin:10px 0;display:none}
 @media(max-width:1250px){.brand-sub{display:none}.grid{grid-template-columns:repeat(3,minmax(0,1fr))}.topmetrics{grid-template-columns:1fr}.resources{border-left:none;padding-left:0}}@media(max-width:850px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.pill{padding:8px 9px}.resource{padding:8px 9px}}
 @media(max-width:550px){body{padding:12px}header{flex-wrap:wrap;gap:7px;align-items:flex-start}.brand{gap:7px;min-width:100%}.mark{transform:scale(.8);width:28px}.clock b{font-size:13px}.clock{font-size:10px;max-width:100%;text-align:left;margin-left:35px}h1{font-size:20px}.summary{grid-template-columns:repeat(3,minmax(0,1fr))}.resources{grid-template-columns:1fr}.grid{grid-template-columns:1fr}.section-head h2{font-size:18px}.pill b{font-size:21px}.card{min-height:160px}}
 @media(prefers-reduced-motion:reduce){.live,.live .spinner,.live .dot{animation:none}}
 
.topmetrics.no-resource{grid-template-columns:1fr}.demobanner{padding:10px 14px;border-radius:8px;background:#34324f;color:#f6dbab;margin:10px 0;font-weight:650}.resource small{line-height:1.4}
"""
if __name__ == "__main__":
    main()

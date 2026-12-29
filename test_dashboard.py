import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
import dashboard as d

class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.t=dt.datetime(2024,1,1,tzinfo=dt.timezone.utc)
        self.p=d.demo_snapshot(self.t)
    def normalize(self,p=None):
        return d.normalize(p if p is not None else self.p,self.t)[0]
    def test_demo_status(self):
        rows={r["id"]:r for r in self.normalize()}
        self.assertEqual(rows["simulation"]["status"],"running")
        self.assertEqual(rows["stale"]["status"],"unknown")
        self.assertEqual(rows["tests"]["status"],"completed")
    def test_running_waiting_expire(self):
        rows,_=d.normalize(self.p,self.t+dt.timedelta(seconds=60))
        self.assertFalse(any(r["status"] in ("running","waiting") for r in rows))
        self.assertEqual(sum(r["status"]=="unknown" for r in rows),3)
    def test_source_future_ttl_invalid(self):
        for k,v in [("status_source",["untrusted"]),("heartbeat_ttl_seconds",361),("updated_at","2030-01-01T00:00:00Z"),("status",[])]:
            p=d.demo_snapshot(self.t);p["projects"][0][k]=v
            self.assertEqual(next(r for r in self.normalize(p) if r["id"]=="simulation")["status"],"unknown")
    def test_duplicate(self):
        self.p["projects"].append(self.p["projects"][0].copy())
        self.assertEqual(next(r for r in self.normalize() if r["id"]=="simulation")["note"],"DUPLICATE_ID")
    def test_invalid_schema(self):
        self.assertEqual(d.normalize({"schema_version":True,"projects":[]},self.t)[1],"INVALID_OR_MISSING_SNAPSHOT")
    def test_progress(self):
        for a,b in [(1,0),(True,2),(3,2),(float("nan"),3),(1,float("inf"))]:
            self.assertIsNone(d.valid_progress({"current":a,"total":b,"unit":"x"}))
    def test_escape_no_exec(self):
        self.p["projects"][0]["title"]="<script>alert('pwn')</script>"
        self.p["projects"][0]["stage"]='<img src="https://bad.invalid">'
        txt=d.render(self.normalize(),"",self.t,demo=True)
        self.assertNotIn("<script>alert",txt)
        self.assertNotIn('<img src=',txt)
        self.assertIn("&lt;script&gt;",txt)
        self.assertIn("synthetic projects only",txt)
        self.assertEqual(txt.count('class="card running live"'),1)
        self.assertIn('data-status="waiting"',txt)
        self.assertIn("default-src 'none'",txt)
    def test_atomic_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"input.json";out=Path(folder)/"output.html"
            d.atomic_write(p,json.dumps(self.p))
            self.assertEqual(d.read_snapshot(p),self.p)
            d.main(["--demo","--once","--output",str(out),"--lang","zh","--resources"])
            self.assertIn("合成项目",out.read_text(encoding="utf8"))
            d.atomic_write(p,"{")
            self.assertIsNone(d.read_snapshot(p))
            d.main(["--once","--input",str(p),"--output",str(out)])
            self.assertIn("INVALID_OR_MISSING_SNAPSHOT",out.read_text(encoding="utf8"))
    def test_active_and_history_layout(self):
        txt=d.render(self.normalize(),"",self.t)
        active=txt.split('id="active-grid"',1)[1].split('id="history-grid"',1)[0]
        history=txt.split('id="history-grid"',1)[1]
        self.assertIn('Synthetic agent worker',active)
        self.assertNotIn('Example review agent',active)
        self.assertIn('Example review agent',history)
        self.assertIn('history.appendChild(c)',txt)
        self.assertIn('no-active',txt)
    def test_size_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/"input.json";p.write_bytes(b" "*512001)
            self.assertIsNone(d.read_snapshot(p))
if __name__=="__main__":
    unittest.main()

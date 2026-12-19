"""Power bank production line simulator.
Backend (state machine + quality checks) + Flask HMI + InfluxDB writer.
Stations: 1 Casing -> 2 Battery cell -> 3 Charging PCB -> 4 USB port/end cap
"""
import os
import random
import threading
import time

from flask import Flask, jsonify, render_template_string
from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS

URL = os.getenv("INFLUX_URL", "http://localhost:8086")
TOKEN = os.getenv("INFLUX_TOKEN", "my-super-secret-token")
ORG = os.getenv("INFLUX_ORG", "srh")
BUCKET = os.getenv("INFLUX_BUCKET", "production")

STATE_CODE = {"IDLE": 0, "RUNNING": 1, "STOPPED": 2, "FAULTED": 3}
OVERTEMP = 75.0          # deg C -> machine fault
JAM_PROBABILITY = 0.003  # per part -> machine fault
CYCLE_SECONDS = 2        # time to produce one part

# Tolerances (the "why" behind every defect)
CASE_NOM, CASE_TOL = 100.0, 0.40    # mm, casing length
CAPACITY_MIN = 9500                 # mAh (nominal 10000 mAh cell)
VOUT_NOM, VOUT_TOL = 5.0, 0.25      # V, USB output voltage
PULL_MIN = 15.0                     # N, USB port pull-out force


def inspect_part():
    """Simulate one power bank. Returns (measurements, category, reason).
    category/reason are None if the part is good."""
    m = {
        "case_mm": random.gauss(CASE_NOM, 0.15),
        "capacity_mah": random.gauss(10000, 230),
        "vout_v": random.gauss(VOUT_NOM, 0.11),
        "pull_n": random.gauss(22, 3.5),
    }
    if abs(m["case_mm"] - CASE_NOM) > CASE_TOL:
        return m, "Station 1 Casing", (
            f"Casing length {m['case_mm']:.2f} mm outside "
            f"{CASE_NOM}±{CASE_TOL} mm (moulding error)")
    if m["capacity_mah"] < CAPACITY_MIN:
        return m, "Station 2 Battery cell", (
            f"Cell capacity {m['capacity_mah']:.0f} mAh below minimum {CAPACITY_MIN} mAh")
    if abs(m["vout_v"] - VOUT_NOM) > VOUT_TOL:
        return m, "Station 3 Charging PCB", (
            f"Output voltage {m['vout_v']:.2f} V outside "
            f"{VOUT_NOM}±{VOUT_TOL} V (faulty regulator)")
    if m["pull_n"] < PULL_MIN:
        return m, "Station 4 USB port/end cap", (
            f"USB port pull-out force {m['pull_n']:.1f} N below minimum {PULL_MIN:.0f} N (loosely mounted)")
    return m, None, None


class Line:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "IDLE"
        self.temp = 25.0
        self.fault = None
        self.produced = self.good = self.defective = 0
        self.cycle = 0
        self.last_part = None
        self.rejects = []  # newest first

    # ---- commands (called by HMI buttons) ----
    def start(self):
        with self.lock:
            if self.state in ("IDLE", "STOPPED"):
                self.state = "RUNNING"

    def stop(self):
        with self.lock:
            if self.state == "RUNNING":
                self.state = "STOPPED"

    def reset(self):
        with self.lock:
            self.state = "IDLE"
            self.fault = None
            self.temp = 30.0  # simulated cool-down
            self.produced = self.good = self.defective = 0
            self.rejects = []
            self.last_part = None

    # ---- internals ----
    def _fault(self, msg):
        self.state = "FAULTED"
        self.fault = msg

    def tick(self):
        """Called once per second. Returns (snapshot, reject_points)."""
        points = []
        with self.lock:
            if self.state == "RUNNING":
                self.temp += random.uniform(-0.3, 0.3)
                if self.temp > OVERTEMP:
                    self._fault(f"Overtemperature {self.temp:.1f} °C > {OVERTEMP} °C")
                else:
                    self.cycle += 1
                    if self.cycle >= CYCLE_SECONDS:
                        self.cycle = 0
                        self._make_part(points)
            else:
                self.temp += (25.0 - self.temp) * 0.05
            return self.snapshot(), points

    def _make_part(self, points):
        if random.random() < JAM_PROBABILITY:
            self._fault(f"Mechanical jam at station {random.randint(1, 4)}")
            return
        m, cat, reason = inspect_part()
        self.produced += 1
        if cat is None:
            self.good += 1
            self.last_part = {"id": self.produced, "ok": True, "text": "OK", "m": m}
        else:
            self.defective += 1
            self.last_part = {"id": self.produced, "ok": False, "text": reason, "m": m}
            self.rejects.insert(0, f"#{self.produced}: {reason}")
            self.rejects = self.rejects[:10]
            points.append(Point("reject").tag("category", cat)
                          .field("count", 1).field("detail", reason))

    def snapshot(self):
        return {
            "state": self.state, "state_code": STATE_CODE[self.state],
            "temperature": round(self.temp, 2), "fault": self.fault,
            "produced": self.produced, "good": self.good,
            "defective": self.defective,
            "last_part": self.last_part, "rejects": list(self.rejects),
        }


line = Line()
app = Flask(__name__)

HMI = """<!doctype html><html><head><meta charset="utf-8">
<title>Power Bank Line HMI</title>
<style>
 body{font-family:Arial,sans-serif;background:#1e1e24;color:#eee;margin:0;padding:24px}
 h1{margin-top:0} .row{display:flex;gap:16px;flex-wrap:wrap;margin-bottom:16px}
 .card{background:#2b2b35;border-radius:10px;padding:16px;min-width:150px}
 .big{font-size:32px;font-weight:bold}
 button{font-size:18px;padding:12px 28px;border:0;border-radius:8px;cursor:pointer;margin-right:8px;color:#fff}
 #start{background:#2e9e4f} #stop{background:#d98b1c} #reset{background:#4a6fd8}
 #state{padding:6px 16px;border-radius:20px;font-weight:bold}
 .IDLE{background:#666}.RUNNING{background:#2e9e4f}.STOPPED{background:#d98b1c}.FAULTED{background:#c62828}
 #fault{display:none;background:#c62828;padding:14px;border-radius:8px;margin-bottom:16px;font-weight:bold}
 li{margin:4px 0} a{color:#7cb7ff}
</style></head><body>
<h1>Power Bank Production Line – HMI</h1>
<div id="fault"></div>
<div class="row">
 <button id="start" onclick="cmd('start')">START</button>
 <button id="stop" onclick="cmd('stop')">STOP</button>
 <button id="reset" onclick="cmd('reset')">RESET</button>
</div>
<div class="row">
 <div class="card">State<div><span id="state" class="IDLE">IDLE</span></div></div>
 <div class="card">Temperature<div class="big"><span id="temp">-</span> °C</div></div>
 <div class="card">Produced<div class="big" id="produced">0</div></div>
 <div class="card">Good<div class="big" id="good" style="color:#5fd37f">0</div></div>
 <div class="card">Defective<div class="big" id="defective" style="color:#ff6b6b">0</div></div>
</div>
<div class="row">
 <div class="card" style="flex:1">Stations: Casing → Battery cell → Charging PCB → USB port/end cap
  <h3>Last part</h3><div id="last">-</div></div>
 <div class="card" style="flex:1"><h3>Last defects (reason)</h3><ul id="rejects"></ul></div>
</div>
<p><a href="http://localhost:3000" target="_blank">Open Grafana dashboard</a></p>
<script>
async function cmd(c){await fetch('/api/'+c,{method:'POST'});refresh();}
async function refresh(){
 const s=await (await fetch('/api/status')).json();
 const st=document.getElementById('state');st.textContent=s.state;st.className=s.state;
 temp.textContent=s.temperature.toFixed(1);produced.textContent=s.produced;
 good.textContent=s.good;defective.textContent=s.defective;
 const f=document.getElementById('fault');
 if(s.fault){f.style.display='block';f.textContent='FAULT: '+s.fault+' – press RESET';}else f.style.display='none';
 last.textContent=s.last_part?('Part #'+s.last_part.id+': '+(s.last_part.ok?'OK':'DEFECTIVE – '+s.last_part.text)):'-';
 rejects.innerHTML=s.rejects.map(r=>'<li>'+r+'</li>').join('');
}
setInterval(refresh,1000);refresh();
</script></body></html>"""


@app.get("/")
def index():
    return render_template_string(HMI)


@app.get("/api/status")
def status():
    with line.lock:
        return jsonify(line.snapshot())


@app.post("/api/<cmd>")
def command(cmd):
    if cmd in ("start", "stop", "reset"):
        getattr(line, cmd)()
        return jsonify(ok=True)
    return jsonify(ok=False), 404


def influx_loop():
    client = write_api = None
    while True:
        time.sleep(1)
        snap, reject_points = line.tick()
        try:
            if write_api is None:
                client = InfluxDBClient(url=URL, token=TOKEN, org=ORG)
                write_api = client.write_api(write_options=SYNCHRONOUS)
            p = (Point("machine")
                 .field("temperature", float(snap["temperature"]))
                 .field("state_code", int(snap["state_code"]))
                 .field("produced", int(snap["produced"]))
                 .field("good", int(snap["good"]))
                 .field("defective", int(snap["defective"])))
            write_api.write(bucket=BUCKET, record=[p] + reject_points)
        except Exception as e:  # keep the machine running even if DB is down
            print("InfluxDB write failed:", e, flush=True)
            write_api = None


if __name__ == "__main__":
    threading.Thread(target=influx_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=5000)

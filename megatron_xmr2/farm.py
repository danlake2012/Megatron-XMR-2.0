"""Read-only XMRig telemetry for the configured Monero farm."""
import json
import shlex
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

OPTIMUS = {"name":"OPTIMUS","host":"192.168.1.208","user":"lakeops-1"}

WORKERS = [
    {"name": "DELL 5400", "host": "192.168.1.107", "user": "dan"},
    {"name": "DELL 5420", "host": "192.168.1.167", "user": "dan"},
    OPTIMUS,
]


def read_config():
    path = Path.home() / ".config/megatron-xmr2/config.json"
    data = json.loads(path.read_text()) if path.exists() else {"workers": WORKERS, "poll_seconds": 10}
    if not isinstance(data.get("workers"), list):
        raise ValueError("workers must be a list")
    for worker in data["workers"]:
        if not all(worker.get(k) for k in ("name", "host", "user")):
            raise ValueError("Worker must have name, host and user")
        if worker["host"].startswith("-") or worker["user"].startswith("-"):
            raise ValueError("Invalid SSH target")
    data["poll_seconds"] = max(5, min(60, int(data.get("poll_seconds", 10))))
    return data


def fetch_json(address):
    with urlopen(address, timeout=3) as response:
        return json.load(response)


def rate_from(summary):
    if not isinstance(summary, dict):
        return None
    rates = ((summary.get("hashrate") or {}).get("total") or [])
    for i in (1, 0, 2):
        if len(rates) > i and type(rates[i]) in (float, int) and 0 < rates[i] < 1e12:
            return float(rates[i])
    return None


def local_temp():
    for dev in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            if (dev / "name").read_text().strip() != "k10temp":
                continue
            for p in dev.glob("temp*_label"):
                if p.read_text().strip() == "Tctl":
                    return round(int(p.with_name(p.name.replace("_label", "_input")).read_text()) / 1000, 1)
        except (OSError, ValueError):
            pass
    return None


REMOTE_SCRIPT = """import json,urllib.request,pathlib
d={'miner':None,'temp':None}
try:
 with urllib.request.urlopen('http://127.0.0.1:18088/2/summary',timeout=3) as r: d['miner']=json.load(r)
except Exception as e: d['error']=str(e)
try:
 v=[]
 for h in pathlib.Path('/sys/class/hwmon').glob('hwmon*'):
  if (h/'name').read_text().strip() in ('coretemp', 'k10temp'):
   v += [int(p.read_text())/1000 for p in h.glob('temp*_input')]
 d['temp']=round(max(v),1) if v else None
except (OSError,ValueError): pass
print(json.dumps(d))
"""


@dataclass
class Reading:
    name: str
    host: str
    rate: float | None = None
    temp: float | None = None
    uptime: int | None = None
    when: float | None = None
    error: str = ""

    def is_live(self, now=None):
        now = time.time() if now is None else now
        return self.when is not None and 0 <= now - self.when <= 35 and self.rate is not None and self.rate > 0


def parse(name, host, data):
    miner = data.get("miner")
    rate = rate_from(miner)
    uptime = (miner or {}).get("uptime") if isinstance(miner, dict) else None
    if type(uptime) is not int or uptime < 0:
        uptime = None
    return Reading(name=name, host=host, rate=rate,
                   temp=data.get("temp"), uptime=uptime,
                   when=time.time() if rate is not None else None,
                   error=data.get("error", "") if rate is not None else data.get("error", "No positive XMRig hashrate"))


def local():
    data = {"temp": local_temp(), "miner": None}
    try:
        data["miner"] = fetch_json("http://127.0.0.1:18088/2/summary")
    except Exception as exc:
        data["error"] = str(exc)
    return parse("MEGATRON", "localhost", data)


def remote(worker, port=18088, algo=None, pool=None):
    host = worker["host"]
    name = worker["name"]
    target = worker["user"] + "@" + host
    args = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=4", "-o", "ConnectionAttempts=1",
            target, "python3 -c " + shlex.quote(REMOTE_SCRIPT.replace(":18088/", f":{port}/"))]
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=10)
        if result.returncode and "Bad owner or permissions on /etc/ssh/" in result.stderr:
            result = subprocess.run([args[0], "-F", "/dev/null", *args[1:]],
                                    capture_output=True, text=True, timeout=10)
        if result.returncode:
            raise RuntimeError(result.stderr.strip()[:240] or "SSH telemetry failed")
        data = json.loads(result.stdout)
        miner = data.get("miner") or {}
        if algo and (miner.get("algo") != algo or (miner.get("connection") or {}).get("pool") != pool):
            data["miner"] = None
        return parse(name, host, data)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        return Reading(name=name, host=host, error=str(exc)[:240])


def collect(workers):
    with ThreadPoolExecutor(max_workers=max(1, min(12, 1 + len(workers)))) as executor:
        futures = [executor.submit(local)] + [executor.submit(remote, w) for w in workers]
        readings = [future.result() for future in futures]
    try:
        node = fetch_json("http://127.0.0.1:18081/get_info")
    except Exception as exc:
        node = {"error": str(exc)}
    return readings, node

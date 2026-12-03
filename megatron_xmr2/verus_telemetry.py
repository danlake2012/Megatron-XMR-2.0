"""Read ccminer's local summary on each configured Verus worker."""
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import socket
import subprocess
import sys


def probe():
    with socket.create_connection(("127.0.0.1", 4068), timeout=2) as conn:
        conn.sendall(b"summary\n")
        with conn.makefile("rb") as stream:
            raw = stream.read(8192).decode("ascii").strip("\x00|\r\n")
    fields = dict(part.split("=", 1) for part in raw.split(";") if "=" in part)
    if fields.get("ALGO", "").lower() != "verus":
        raise ValueError("Different algorithm")
    khs = float(fields["KHS"])
    if not math.isfinite(khs) or khs < 0:
        raise ValueError("Invalid speed")
    return dict(mhs=khs / 1000, temp=temperature(), uptime=int(fields["UPTIME"]),
                accepted=int(fields["ACC"]), rejected=int(fields["REJ"]))


def temperature():
    temps = []
    for chip in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            if (chip / "name").read_text().strip() in {"coretemp", "k10temp"}:
                temps.extend(int(p.read_text()) / 1000 for p in chip.glob("temp*_input"))
        except (OSError, ValueError):
            continue
    return max(temps, default=None)


def probe_xelis():
    # The miner sends one HTTP response as soon as the loopback socket opens.
    from http.client import HTTPResponse
    with socket.create_connection(("127.0.0.1", 4070), timeout=2) as conn:
        response = HTTPResponse(conn)
        response.begin()
        data = json.loads(response.read(4096))
    return dict(khs=int(data["hashrate"]) / 1000, temp=temperature(),
                accepted=int(data["accepted"]), rejected=int(data["rejected"]))


def collect_verus(workers, xelis=False):
    script = Path(__file__).read_text()

    def read(worker):
        try:
            if worker is None:
                return probe_xelis() if xelis else probe()
            result = subprocess.run(
                ["ssh", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                 "-o", "ConnectTimeout=3", worker["user"] + "@" + worker["host"], "python3 - xel" if xelis else "python3 -"],
                input=script, text=True, capture_output=True, check=True, timeout=7)
            return json.loads(result.stdout)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return None

    with ThreadPoolExecutor(max_workers=4) as executor:
        return dict(zip(["MEGATRON", *(w["name"].upper() for w in workers)],
                        executor.map(read, [None, *workers])))


if __name__ == "__main__":
    print(json.dumps(probe_xelis() if sys.argv[1:] == ["xel"] else probe()))

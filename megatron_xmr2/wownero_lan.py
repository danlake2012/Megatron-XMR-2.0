"""Run a local WOW signing proxy and reach the Dell miners through SSH."""
import json
import os
import secrets
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .farm import remote
from .wow_attribution import worker_listener
from .zephyr import port_open, secret_fd, wait_until

PORT = 34571
ENDPOINT = f"127.0.0.1:{PORT}"
DELLS = {"192.168.1.107", "192.168.1.167"}
OPTIMUS_HOST = "192.168.1.208"
WORKERS = DELLS | {OPTIMUS_HOST}
PROXY = Path.home() / ".local/share/megatron-xmr2/xmrig-proxy"
API_PORT = 18090

# Keep the miner tied to the SSH stream. EOF stops it even if MEGATRON exits.
WORKER = """
import json, os, resource, selectors, signal, subprocess, sys
from pathlib import Path
if subprocess.run(["pgrep", "-x", "xmrig"], stdout=subprocess.DEVNULL).returncode == 0:
    sys.exit("Another XMRig instance is already running.")
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
fd = os.memfd_create("wow-worker")
os.fchmod(fd, 0o600)
os.write(fd, sys.stdin.buffer.readline())
os.lseek(fd, 0, os.SEEK_SET)
guarded = "--thermal-guard" in sys.argv
sensors = [path for chip in Path("/sys/class/hwmon").glob("hwmon*")
           if (chip / "name").read_text().strip() in {"coretemp", "k10temp"}
           for path in chip.glob("temp*_input")] if guarded else []
if guarded and not sensors:
    sys.exit("CPU temperature unavailable.")
paused = False
binary = Path.home() / "xmrig/build/xmrig"
try:
    miner = subprocess.Popen([str(binary), "--config", f"/proc/self/fd/{fd}"],
                             stdin=subprocess.DEVNULL, pass_fds=(fd,))
finally:
    os.close(fd)
with selectors.DefaultSelector() as events:
    events.register(sys.stdin.fileno(), selectors.EVENT_READ)
    try:
        while miner.poll() is None and not events.select(1):
            if guarded:
                temperature = max(int(path.read_text()) for path in sensors)
                if temperature >= 80000 and not paused:
                    miner.send_signal(signal.SIGSTOP)
                    paused = True
                elif temperature <= 70000 and paused:
                    miner.send_signal(signal.SIGCONT)
                    paused = False
    finally:
        if miner.poll() is None:
            if paused:
                miner.send_signal(signal.SIGCONT)
            miner.terminate()
            try:
                miner.wait(timeout=8)
            except subprocess.TimeoutExpired:
                miner.kill()
                miner.wait()
sys.exit(miner.returncode)
"""


def worker_config(name, token, threads):
    return {
        "autosave": False, "watch": False, "colors": False,
        "http": {"enabled": True, "host": "127.0.0.1", "port": API_PORT, "restricted": True},
        "randomx": {"rdmsr": False, "wrmsr": False},
        "cpu": {"enabled": True, "huge-pages": True, "rx/wow": [-1] * threads},
        "opencl": False, "cuda": False,
        "pools": [{"url": ENDPOINT, "user": name, "pass": token, "algo": "rx/wow"}],
    }


class WowLan:
    def __init__(self):
        self.proxy = None
        self.sessions = {}
        self.listeners = {}
        self.token = None

    def active(self):
        return self.proxy is not None and self.proxy.poll() is None

    def _open_proxy(self, pool):
        if not PROXY.is_file():
            raise RuntimeError("The MEGATRON XMRig Proxy binary is missing.")
        if self.active() or port_open(PORT):
            raise RuntimeError("The WOW proxy port is already in use.")
        self.close()
        token = secrets.token_hex(24)
        config = {
            "autosave": False, "watch": False, "colors": False, "mode": "extra_nonce",
            "bind": [{"host": "127.0.0.1", "port": PORT, "tls": False}],
            "access-password": token, "donate-level": 0, "pools": [pool],
            "custom-diff": 10000, "custom-diff-stats": True,
        }
        fd = secret_fd("wow-proxy", json.dumps(config).encode())
        try:
            os.fchmod(fd, 0o600)
            self.proxy = subprocess.Popen(
                [sys.executable, "-c",
                 "import os,resource,sys; resource.setrlimit(resource.RLIMIT_CORE,(0,0)); os.execv(sys.argv[1],sys.argv[1:])",
                 str(PROXY), "--config", f"/proc/self/fd/{fd}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, pass_fds=(fd,),
            )
        finally:
            os.close(fd)
        try:
            wait_until(lambda: port_open(PORT), 8)
            self.token = token
        except BaseException:
            self.close()
            raise

    def running(self, worker):
        session = self.sessions.get(worker["host"])
        return session is not None and session.poll() is None

    def stop_worker(self, worker):
        listener = self.listeners.pop(worker["host"], None)
        if listener is not None:
            listener.close()
        session = self.sessions.pop(worker["host"], None)
        if session is not None:
            try:
                session.stdin.close()
            except OSError:
                pass
            try:
                session.wait(timeout=10)
            except subprocess.TimeoutExpired:
                session.terminate()
                try:
                    session.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    session.kill()
                    session.wait()
        return worker["name"] + " stopped."

    def connect_worker(self, worker, threads=8):
        host, name = worker["host"], worker["name"]
        if host not in WORKERS or not self.active() or not self.token:
            raise RuntimeError(f"{name}: the managed WOW proxy is unavailable.")
        if self.running(worker):
            raise RuntimeError(f"{name}: already connected. Stop this worker before retrying.")
        self.stop_worker(worker)
        listener = worker_listener(name, self.token, PORT)
        self.listeners[host] = listener
        args = ["ssh", "-F", "/dev/null", "-T", "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5",
                "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=5",
                "-o", "ServerAliveCountMax=2", "-R", f"{ENDPOINT}:127.0.0.1:{listener.server_address[1]}",
                worker["user"] + "@" + worker["host"], "python3 -c " + shlex.quote(WORKER) + " --thermal-guard"]
        try:
            session = subprocess.Popen(args, stdin=subprocess.PIPE,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except BaseException:
            self.stop_worker(worker)
            raise
        self.sessions[host] = session
        count = {"192.168.1.107": min(3, threads), OPTIMUS_HOST: 12}.get(worker["host"], threads)
        worker_settings = worker_config(worker["name"], self.token, count)
        worker_settings["cpu"]["rx/wow"] = list(range(count))
        try:
            session.stdin.write(json.dumps(worker_settings).encode() + b"\n")
            session.stdin.flush()

            def verified():
                if session.poll() is not None:
                    reason = session.stderr.read(480).decode(errors="replace").strip()
                    raise RuntimeError(f"{name}: SSH worker exited. {reason}")
                return remote(worker, API_PORT, "rx/wow", ENDPOINT).rate
            wait_until(verified, 90)
        except BaseException:
            self.stop_worker(worker)
            raise
        return name + " is hashing RandomWOW."

    def start(self, pool, workers, threads=8):
        targets = [worker for worker in workers if worker["host"] in WORKERS]
        if not targets:
            raise RuntimeError("No supported remote worker selected.")
        if not self.active():
            self._open_proxy(pool)
        return " ".join(self.connect_worker(worker, threads) for worker in targets)

    def close(self):
        for host in list(self.sessions):
            self.stop_worker({"host": host, "name": host})
        self.token = None
        if self.proxy is not None:
            self.proxy.terminate()
            try:
                self.proxy.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proxy.kill()
                self.proxy.wait()
            self.proxy = None

"""App-owned Wownero solo miner. Wallet signing material stays in local memory."""
import json
import os
import re
import sqlite3
import subprocess
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Thread

from .wow_attribution import DaemonForwarder, Listener, LOCAL_PORT
from .farm import OPTIMUS, local_temp, remote
from .wownero_daemon import URL, info
from .wownero_lan import ENDPOINT, WORKERS, WowLan
from .zephyr_telemetry import estimates, hashrate_history, positive
from .wownero_wallet import WOW_DAEMON, wallet_connection
from .zephyr import (
    ZEPH_RPC, action_lock, local_xmrig_running, port_open, rate_from,
    ready, request, rpc, secret_fd, wait_until,
)

XMRIG = Path.home() / "monero-mining/xmrig-6.26.0/xmrig"
API_PORT = 18090
API = f"http://127.0.0.1:{API_PORT}/2/summary"
KEY = re.compile(r"[0-9a-fA-F]{64}\Z")
SENSITIVE = re.compile(r"secret|spend.key|password|mnemonic|seed", re.I)
LONG_HEX = re.compile(r"\b[0-9a-fA-F]{64,}\b")


def get_config(address, signing_key, threads):
    return {
        "autosave": False, "colors": False, "watch": False,
        "http": {"enabled": True, "host": "127.0.0.1", "port": API_PORT, "restricted": True},
        "randomx": {"rdmsr": False, "wrmsr": False},
        "cpu": {"enabled": True, "huge-pages": True,
                "rx/wow": [-1] * threads},
        "opencl": False, "cuda": False,
        "pools": [{"url": WOW_DAEMON, "coin": "wownero", "algo": "rx/wow",
                   "user": address, "daemon": True, "spend-secret-key": signing_key}],
    }


def launch(config, dry_run=False):
    fd = secret_fd("wownero-xmrig-config", json.dumps(config).encode("utf-8"))
    try:
        os.fchmod(fd, 0o600)
        cmd = [str(XMRIG), "--config", f"/proc/self/fd/{fd}"]
        if dry_run:
            cmd.append("--dry-run")
        return subprocess.Popen(cmd, pass_fds=(fd,), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    finally:
        os.close(fd)


def wallet_signing_config(wallet, password, software_dir, threads):
    with wallet_connection(wallet, password, software_dir) as (session, address):
        data = request(session.url + "/json_rpc",
                       {"jsonrpc": "2.0", "id": "local-signer", "method": "query_key",
                        "params": {"key_type": "spend_key"}}, session.opener)
        result = data.get("result")
        key = result.get("key") if isinstance(result, dict) else None
        if not isinstance(key, str) or not KEY.fullmatch(key) or int(key, 16) == 0:
            raise RuntimeError("The wallet could not provide a local signing key. A full spend-capable wallet is required.")
        return address, get_config(address, key, threads)


def validate_template(address):
    sample = rpc(URL, "getblocktemplate", {"wallet_address": address, "reserve_size": 8})
    if (sample.get("status") != "OK" or sample.get("untrusted")
            or not all(sample.get(k) for k in ("blocktemplate_blob", "blockhashing_blob", "seed_hash"))):
        raise RuntimeError("Wownero did not supply a usable solo block template.")


def zephyr_active():
    if not port_open(17767):
        return False
    state = request(ZEPH_RPC + "/mining_status")
    if state.get("status") != "OK" or type(state.get("active")) is not bool:
        raise RuntimeError("MEGATRON could not verify whether Zephyr is mining.")
    return state["active"]


class WowMiner:
    def __init__(self):
        self.process = None
        self.submit_listener = None
        self.logs = deque(maxlen=80)
        self.lan = WowLan()
        self.wallet_generation = 0
        self._wallet_unlock = None
        root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        self.history_path = root / "megatron-xmr2/hashrate-history-wow.sqlite3"

    def active(self):
        return self.process is not None and self.process.poll() is None

    def summary(self):
        # A monitor window can observe the miner owned by the original deck.
        try:
            data = request(API)
        except (OSError, ValueError):
            return None
        if data.get("algo") != "rx/wow" or (data.get("connection") or {}).get("pool") not in (WOW_DAEMON, f"127.0.0.1:{LOCAL_PORT}"):
            return None
        return data if rate_from(data) is not None else None

    def telemetry(self, workers=()):
        try:
            node = info()
        except (OSError, RuntimeError, ValueError):
            node = {}
        synced = ready(node)
        workers = [worker for worker in workers if worker["host"] in WORKERS or worker["host"] == OPTIMUS["host"]]
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(remote, worker, API_PORT, "rx/wow", ENDPOINT)
                       for worker in workers]
            local_rate = rate_from(self.summary())
            readings = [future.result() for future in futures]
        total = sum([local_rate or 0] + [reading.rate or 0 for reading in readings]) or None
        header = {}
        if synced:
            try:
                header = rpc(URL, "getlastblockheader").get("block_header") or {}
            except (OSError, RuntimeError, ValueError):
                pass
        difficulty = node.get("difficulty") if synced else None
        interval = node.get("target") if synced else None
        try:
            history, summary = hashrate_history(self.history_path, total, time.time())
        except (OSError, sqlite3.Error):
            history, summary = [], {}
        values = estimates(total, difficulty, None, None, None, None)
        return {
            "height": node.get("height"),
            "block_timestamp": header.get("timestamp") if header.get("height") == (node.get("height") or 0)-1 else None,
            "target": node.get("target_height"),
            "synced": synced,
            "peers": (node.get("incoming_connections_count") or 0)
                     + (node.get("outgoing_connections_count") or 0),
            "mining": self.active(),
            "rate": total,
            "local_rate": local_rate,
            "temp": local_temp(),
            "workers": [{"host": reading.host, "rate": reading.rate, "temp": reading.temp, "uptime": reading.uptime}
                        for reading in readings],
            "difficulty": difficulty if positive(difficulty) else None,
            "interval": interval if positive(interval) else None,
            "history": history, "summary": summary,
            "probabilities": values["probabilities"], "wait": values["wait"],
        }

    def _collect(self, stream):
        with stream:
            for line in stream:
                if not SENSITIVE.search(line):
                    self.logs.append(LONG_HEX.sub("[redacted]", line.strip())[:250])

    def stop_unlocked(self):
        if self.submit_listener is not None:
            self.submit_listener.close()
            self.submit_listener = None
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=4)

    def stop(self):
        with action_lock():
            self.stop_unlocked()
        return "Local Wownero solo miner stopped."

    @property
    def wallet_unlock(self):
        return self._wallet_unlock

    @wallet_unlock.setter
    def wallet_unlock(self, value):
        self.wallet_generation += 1
        self._wallet_unlock = value

    def lock_wallet(self):
        self.wallet_unlock = None

    def terminate_on_exit(self):
        self.lock_wallet()
        self.stop_unlocked()

    def console(self):
        return "\n".join(self.logs.copy()) or "No Wownero miner console entries yet."

    def start_all(self, unlock, threads, workers):
        targets = [worker for worker in workers if worker["host"] in WORKERS]
        missing = [worker for worker in targets if not self.lan.running(worker)]
        local_running = self.active()
        if local_running and not missing:
            return "All configured Wownero miners are already running."
        if not unlock and (not local_running or not self.lan.active()):
            raise RuntimeError("Open your WOW wallet, then select Start all miners.")
        if not ready(info()):
            raise RuntimeError("Wait for the Wownero node to synchronize, then retry.")
        results = []
        if not local_running:
            results.append(self.start(*unlock, threads))
        for worker in missing:
            try:
                if self.lan.active():
                    results.append(self.lan.connect_worker(worker))
                else:
                    results.append(self.start_dells(*unlock, [worker]))
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
                results.append(f"{worker['name']} failed: {error}")
        return " ".join(results)

    def start_dells(self, wallet, password, software, workers):
        with action_lock():
            if not ready(info()):
                raise RuntimeError("Wownero must finish synchronizing before starting the Dells.")
            address, config = wallet_signing_config(wallet, password, software, 4)
            validate_template(address)
            return self.lan.start(config["pools"][0], workers)

    def start(self, wallet, password, software_dir, threads, restart=False):
        if type(threads) is not int or not 1 <= threads <= len(os.sched_getaffinity(0)):
            raise ValueError("Choose a valid Wownero CPU thread count.")
        with action_lock():
            try:
                node = info()
            except (OSError, RuntimeError, ValueError) as error:
                raise RuntimeError("Start the local Wownero daemon and let it synchronize first.") from error
            if not ready(node):
                raise RuntimeError("Wownero must finish synchronizing before solo mining.")
            if zephyr_active() or port_open(18088) or port_open(18089):
                raise RuntimeError("Stop the local Monero or Zephyr miner before starting Wownero.")
            own = self.active()
            if restart and not own:
                raise RuntimeError("There is no app-managed Wownero miner to restart.")
            if not restart and (own or local_xmrig_running() or port_open(API_PORT)):
                raise RuntimeError("Another local miner or mining API is active.")
            if not XMRIG.is_file():
                raise RuntimeError("The installed MEGATRON XMRig binary could not be found.")
            address, conf = wallet_signing_config(wallet, password, software_dir, threads)
            validate_template(address)
            if own:
                self.stop_unlocked()
            if local_xmrig_running() or port_open(API_PORT) or zephyr_active():
                raise RuntimeError("Another local miner started during Wownero preflight.")
            self.logs.clear()
            self.submit_listener = Listener(DaemonForwarder, LOCAL_PORT)
            conf["pools"][0]["url"] = f"127.0.0.1:{LOCAL_PORT}"
            try:
                self.process = launch(conf)
            except BaseException:
                self.stop_unlocked()
                raise
            Thread(target=self._collect, args=(self.process.stdout,), daemon=True).start()
            try:
                def verify():
                    if not self.active():
                        raise RuntimeError("XMRig exited. See the Wownero miner console.")
                    if zephyr_active() or port_open(18088) or port_open(18089):
                        raise RuntimeError("Another local miner started during Wownero startup.")
                    if any("job error" in line.lower() for line in self.logs.copy()):
                        raise RuntimeError("XMRig rejected the Wownero template. See the miner console.")
                    return self.summary() is not None
                wait_until(verify, 60)
            except BaseException:
                self.stop_unlocked()
                raise
        return "Wownero solo mining verified on the local node."

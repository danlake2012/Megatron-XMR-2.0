"""Loopback Zephyr RPC, existing wallet session, and explicit local mining controls."""
import errno
import fcntl
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from urllib.request import (
    HTTPRedirectHandler,
    ProxyHandler, Request, build_opener,
)

from .block_alarm import new_block_rewards
from .farm import rate_from

HOME = Path.home()
PACKAGE = HOME / "zephyr-wallet/zephyr-cli-linux-v2.3.0"
WALLET_ROOT = HOME / "zephyr-wallet"
DATA = HOME / ".zephyr"
ZEPH_RPC = "http://127.0.0.1:17767"
ZEPHYR_PRIORITY_PEER = "remote-node.zephyrprotocol.com:17766"
XMR_RPC = "http://127.0.0.1:18081"
XMR_API = "http://127.0.0.1:18088"
MONERO_MINER = "megatron-xmr-miner.service"
ZEPHYR_MINER = "megatron-zephyr-miner.service"
ZEPHYR_NODE = "megatron-zephyr-node.service"
MONERO_NODE = "megatron-xmr-node.service"
ATOMIC = 10**12
SERVICES = {MONERO_MINER, ZEPHYR_MINER, ZEPHYR_NODE, MONERO_NODE}
READ_METHODS = {"get_address", "get_balance", "get_transfers", "get_height", "refresh",
                "get_version", "getlastblockheader", "getblocktemplate"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class WalletDigest:
    """Zephyr's challenge and authenticated retry must share one TCP connection."""
    def __init__(self, port, username, token):
        self.port = port
        self.username = username
        self.token = token

    def post(self, body, timeout):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        path = "/json_rpc"
        headers = {"Content-Type": "application/json"}
        try:
            connection.request("POST", path, body, headers)
            challenge = connection.getresponse()
            offered = [value for key, value in challenge.getheaders()
                       if key.lower() == "www-authenticate"]
            challenge.read(4096)
            value = next((item for item in offered if "algorithm=MD5," in item
                          and 'qop="auth"' in item and 'realm="monero-rpc"' in item), "")
            nonce = re.search(r'nonce="([A-Za-z0-9+/=]+)"', value)
            if challenge.status != 401 or nonce is None or connection.sock is None:
                raise RuntimeError("Wallet RPC did not require its expected Digest authentication.")
            nonce = nonce[1]
            cnonce = secrets.token_hex(16)
            def md5(value):
                return hashlib.md5(value.encode(), usedforsecurity=False).hexdigest()
            ha1 = md5(f"{self.username}:monero-rpc:{self.token}")
            ha2 = md5(f"POST:{path}")
            digest = md5(f"{ha1}:{nonce}:00000001:{cnonce}:auth:{ha2}")
            headers["Authorization"] = (
                f'Digest username="{self.username}", realm="monero-rpc", nonce="{nonce}", '
                f'uri="{path}", response="{digest}", algorithm=MD5, qop=auth, '
                f'nc=00000001, cnonce="{cnonce}"'
            )
            connection.request("POST", path, body, headers)
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError("Authenticated wallet RPC request failed.")
            return response.read(6_000_001)
        finally:
            connection.close()


def request(url, data=None, opener=None, timeout=4):
    body = None if data is None else json.dumps(data).encode("utf-8")
    if isinstance(opener, WalletDigest):
        if url != f"http://127.0.0.1:{opener.port}/json_rpc" or body is None:
            raise ValueError("Invalid wallet RPC address.")
        raw = opener.post(body, timeout)
    else:
        req = Request(url, body, {"Content-Type": "application/json"})
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=timeout) as response:
            raw = response.read(6_000_001)
    if len(raw) > 6_000_000:
        raise ValueError("RPC response exceeded the allowed size.")
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("RPC returned an unexpected response.")
    return result


def rpc(url, method, params=None, opener=None, timeout=4):
    if method not in READ_METHODS:
        raise ValueError("RPC method is unavailable.")
    body = {"jsonrpc": "2.0", "id": "megatron", "method": method, "params": params or {}}
    response = request(url + "/json_rpc", body, opener, timeout)
    result = response.get("result")
    if response.get("error") or not isinstance(result, dict):
        raise RuntimeError(f"RPC {method} rejected the request.")
    return result


def find_wallet(root=WALLET_ROOT):
    candidates = []
    for keys in root.glob("**/*.keys"):
        file = keys.with_suffix("")
        if keys.is_file() and file.is_file() and not keys.is_symlink() and not file.is_symlink():
            candidates.append(file)
    if len(candidates) != 1:
        raise RuntimeError("Expected one existing Zephyr wallet and its key file.")
    return candidates[0]


def wallet_in_use(wallet):
    """Check the same POSIX record-lock domain used by Zephyr."""
    with wallet.with_name(wallet.name + ".keys").open("rb") as keys:
        try:
            fcntl.lockf(keys, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN):
                return True
            raise
        fcntl.lockf(keys, fcntl.LOCK_UN)
    return False


WALLET_LOCKED = "Another Zephyr wallet session has this wallet open. Close it normally, then retry."


class WalletStartup:
    """Discard process output after mapping known startup errors to safe messages."""
    def __init__(self, process):
        self.message = ""
        self.reader = Thread(target=self.drain, args=(process.stdout,), daemon=True)
        self.reader.start()

    def drain(self, stream):
        with stream:
            for line in stream:
                text = line.lower()
                if b"opened by another wallet" in text or b"wallet file is locked" in text:
                    self.message = WALLET_LOCKED
                elif not self.message and (b"invalid password" in text or b"incorrect password" in text):
                    self.message = "Zephyr rejected the wallet password. Check it and try again."
                elif not self.message and b"password file" in text and b"could not be read" in text:
                    self.message = "Zephyr could not read the in-memory password. Unlock was cancelled."


def secret_fd(name, data):
    fd = os.memfd_create(name, os.MFD_CLOEXEC)
    try:
        if os.write(fd, data) != len(data):
            raise OSError("Could not initialize the private RPC configuration.")
        os.lseek(fd, 0, os.SEEK_SET)
        return fd
    except BaseException:
        os.close(fd)
        raise


def launch_wallet_rpc(port, login, arguments, password=None, binary=None, capture=False,
                      daemon_address="127.0.0.1:17767"):
    binary = binary or PACKAGE / "zephyr-wallet-rpc"
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise RuntimeError("Zephyr wallet RPC executable is unavailable.")
    config = (f"rpc-bind-ip=127.0.0.1\nrpc-bind-port={port}\nrpc-ssl=disabled\n"
              # Zephyr 2.3 disables history and refresh in its restricted mode.
              # The Python RPC allowlist exposes only the wallet operations used here.
              f"rpc-login={login[0]}:{login[1]}\n"
              f"daemon-address={daemon_address}\ndaemon-ssl=disabled\n"
              "no-initial-sync=1\nlog-file=/dev/null\n").encode()
    descriptors = []
    try:
        config_fd = secret_fd("zephyr-wallet-rpc-config", config)
        descriptors.append(config_fd)
        args = [str(binary), "--config-file", f"/proc/self/fd/{config_fd}",
                "--non-interactive", *arguments]
        if password is not None:
            if "\n" in password or "\r" in password:
                raise ValueError("The wallet password cannot contain a line break.")
            password_fd = secret_fd("zephyr-wallet-password", password.encode("utf-8") + b"\n")
            descriptors.append(password_fd)
            args.extend(["--password-file", f"/proc/self/fd/{password_fd}"])
        return subprocess.Popen(args, pass_fds=tuple(descriptors), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                                stderr=subprocess.STDOUT if capture else subprocess.DEVNULL)
    finally:
        for fd in descriptors:
            os.close(fd)


def balance_rows(response):
    # The 2.3 RPC omits the vector when all requested assets have zero balance.
    rows = [] if response == {} else response.get("balances")
    if not isinstance(rows, list):
        raise ValueError("Unexpected wallet balance format.")
    result = {}
    for row in rows:
        asset = row.get("asset_type")
        total, unlocked = row.get("balance"), row.get("unlocked_balance")
        if (not isinstance(asset, str) or type(total) is not int or type(unlocked) is not int
                or not 0 <= unlocked <= total):
            raise ValueError("Invalid wallet balance fields.")
        result[asset] = (total, unlocked)
    result.setdefault("ZPH", (0, 0))
    return result


def transfer_rows(response):
    result = []
    for direction in ("in", "out", "pending", "failed", "pool"):
        for row in response.get(direction, []):
            result.append({key: row.get(key) for key in ("txid", "amount", "asset_type", "height",
                                                         "timestamp", "type", "confirmations")}
                          | {"direction": direction})
    return sorted(result, key=lambda row: row["timestamp"] or 0, reverse=True)


class WalletSession:
    def __init__(self):
        self.process = None
        self.url = ""
        self.opener = None

    @property
    def connected(self):
        return self.process is not None and self.process.poll() is None and self.opener is not None

    def unlock(self, password):
        if self.connected:
            return self.snapshot()
        wallet = find_wallet()
        if wallet_in_use(wallet):
            raise RuntimeError(WALLET_LOCKED)
        login = ("megatron", secrets.token_hex(32))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.process = launch_wallet_rpc(port, login, ["--wallet-file", str(wallet)], password,
                                         capture=True)
        startup = WalletStartup(self.process)
        self.opener = WalletDigest(port, *login)
        try:
            deadline = time.monotonic() + 20
            while self.process.poll() is None and time.monotonic() < deadline:
                try:
                    return self.snapshot()
                except (OSError, http.client.HTTPException):
                    time.sleep(0.25)
            if self.process.poll() is not None:
                startup.reader.join(timeout=0.25)
                raise RuntimeError(startup.message or "Zephyr wallet RPC exited during startup.")
            raise RuntimeError("Zephyr wallet RPC did not become reachable before the startup timeout.")
        except BaseException:
            self.close()
            raise

    def snapshot(self, refresh=False):
        if not self.connected:
            return None
        warnings = []
        try:
            node = daemon_info()
        except (OSError, RuntimeError, ValueError):
            node = None
        synced = node is not None and ready(node)
        if node is None:
            warnings.append("Zephyr daemon unavailable. Showing saved wallet data.")
        elif not synced:
            warnings.append("Zephyr daemon is unsynced. Showing saved wallet data.")
        if refresh and synced:
            try:
                rpc(self.url, "refresh", opener=self.opener, timeout=25)
            except (OSError, RuntimeError, ValueError, http.client.HTTPException):
                warnings.append("Wallet scan could not finish. Showing saved wallet data.")

        address = rpc(self.url, "get_address", {"account_index": 0}, self.opener).get("address")
        if not isinstance(address, str) or not address.startswith("ZEPHYR"):
            raise RuntimeError("Wallet RPC did not return a Zephyr mainnet receiving address.")
        try:
            balances = balance_rows(rpc(self.url, "get_balance", {"all_accounts": True,
                                    "all_assets": True, "strict": True}, self.opener))
        except (OSError, RuntimeError, ValueError, TypeError, http.client.HTTPException):
            balances = None
            warnings.append("Wallet balance unavailable.")
        try:
            height = rpc(self.url, "get_height", opener=self.opener).get("height")
        except (OSError, RuntimeError, ValueError, http.client.HTTPException):
            height = None
            warnings.append("Wallet scan height unavailable.")

        # The pool flag makes Zephyr 2.3 fetch the remote mempool; history must
        # remain independently available from the existing wallet cache.
        try:
            transfers = rpc(self.url, "get_transfers", {"all_accounts": True, "in": True,
                            "out": True, "pending": True, "failed": True, "pool": False}, self.opener)
            rows = transfer_rows(transfers)
        except (OSError, RuntimeError, ValueError, TypeError, http.client.HTTPException):
            warnings.append("Transaction history unavailable.")
            rows = None

        found = []
        if rows is not None:
            confirmed = [row for row in rows if row["type"] == "block" and row["txid"]
                         and type(row["height"]) is int and row["height"] > 0
                         and type(row["amount"]) is int and row["amount"] > 0]
            try:
                found = new_block_rewards(confirmed, address)
            except (OSError, ValueError, TypeError):
                warnings.append("Block alarm state unavailable.")
        return {"address": address, "balances": balances,
                "transfers": rows[:100] if rows is not None else None, "height": height,
                "node": node, "warnings": warnings,
                "new_reward": sum(row["amount"] for row in found)}

    def close(self):
        process, self.process = self.process, None
        self.opener = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=4)


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def ctl(*args):
    command = subprocess.run(["systemctl", "--user", *args], capture_output=True,
                             text=True, timeout=35)
    if command.returncode:
        raise RuntimeError("The systemd user session rejected the service operation.")
    return command.stdout.strip()


def activity(service):
    if service not in SERVICES:
        raise ValueError("Unknown service.")
    return ctl("show", service, "-p", "ActiveState", "--value")


def running(service):
    return activity(service) not in {"inactive", "failed", ""}


def wait_until(check, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.4)
    raise RuntimeError("The service did not reach the expected state before timeout.")


def daemon_info(url=ZEPH_RPC):
    data = request(url + "/get_info")
    if data.get("nettype") != "mainnet" or data.get("status") != "OK":
        raise RuntimeError("Daemon did not identify as a mainnet node.")
    return data


def ready(info):
    return (info.get("synchronized") is True and not info.get("offline") and
            not info.get("untrusted") and not info.get("busy_syncing") and
            type(info.get("height")) is int and info["height"] > 1)


def zephyr_mining_status():
    data = request(ZEPH_RPC + "/mining_status")
    if data.get("status") != "OK" or data.get("untrusted") or type(data.get("active")) is not bool:
        raise RuntimeError("Zephyr mining status could not be verified.")
    return data


def zephyr_mining_active():
    if not port_open(17767):
        return False
    return zephyr_mining_status()["active"]


def stop_native_zephyr():
    result = request(ZEPH_RPC + "/stop_mining", {})
    if result.get("status") != "OK":
        raise RuntimeError("Zephyr refused to stop mining.")
    wait_until(lambda: not zephyr_mining_status()["active"])


def profile_summary(url, pool):
    try:
        data = request(url + "/2/summary", timeout=2)
    except (OSError, ValueError):
        return None
    connection = data.get("connection") or {}
    if data.get("algo") == "rx/0" and connection.get("pool") == pool and rate_from(data):
        return data
    return None


def start_transient(unit, args):
    if unit not in {ZEPHYR_MINER, ZEPHYR_NODE}:
        raise ValueError("Unknown managed service.")
    result = subprocess.run(
        ["systemd-run", "--user", "--quiet", "--collect", "--unit", unit,
         "--property=Restart=no", "--property=TimeoutStopSec=45s", "--", *args],
        capture_output=True, timeout=12,
    )
    if result.returncode:
        raise RuntimeError("The new service could not be started. Check Diagnostics.")


def zephyr_console(service):
    if service not in {ZEPHYR_NODE, ZEPHYR_MINER}:
        raise ValueError("Unknown Zephyr console.")
    process = subprocess.run(["journalctl", "--user", "-u", service, "-n", "12",
                              "--no-pager", "-o", "cat"], capture_output=True, text=True, timeout=5)
    if process.returncode or not process.stdout.strip():
        return "No app-managed service log entries."
    secret = re.compile(r"password|rpc-login|private.key|secret.key|seed|mnemonic", re.I)
    return "\n".join(line[:220] for line in process.stdout.splitlines() if not secret.search(line))


def local_xmrig_running():
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            name = path.read_text().strip().lower()
            if "xmrig" in name and name != "xmrig-proxy":
                return True
        except OSError:
            continue
    return False


@contextmanager
def action_lock():
    state = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "megatron-xmr2"
    state.mkdir(parents=True, exist_ok=True)
    with (state / "coin-process.lock").open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class MiningControls:
    def start_daemon(self):
        with action_lock():
            if running(ZEPHYR_NODE) or port_open(17767) or port_open(17768):
                raise RuntimeError("A local Zephyr daemon or its ports are already in use.")
            binary = PACKAGE / "zephyrd"
            if not binary.is_file() or not DATA.is_dir():
                raise RuntimeError("Existing Zephyr executable or blockchain directory is unavailable.")
            start_transient(ZEPHYR_NODE, [str(binary), "--non-interactive", "--data-dir", str(DATA),
                                        "--rpc-bind-ip", "127.0.0.1", "--rpc-bind-port", "17767",
                                        "--add-priority-node", ZEPHYR_PRIORITY_PEER])
            try:
                wait_until(lambda: port_open(17767), 25)
                daemon_info()
            except (OSError, RuntimeError, ValueError):
                ctl("stop", ZEPHYR_NODE)
                raise
        return "Zephyr node is running. Synchronization is separate."

    def stop_daemon(self):
        with action_lock():
            if running(ZEPHYR_MINER) or port_open(18089) or zephyr_mining_active():
                raise RuntimeError("Stop the Zephyr miner before stopping its daemon.")
            if running(ZEPHYR_NODE):
                ctl("stop", ZEPHYR_NODE)
            else:
                version = rpc(ZEPH_RPC, "get_version")
                if not version.get("hard_forks"):
                    raise RuntimeError("Could not identify the existing Zephyr node.")
                result = request(ZEPH_RPC + "/stop_daemon", {})
                if result.get("status") != "OK":
                    raise RuntimeError("The existing Zephyr daemon refused shutdown.")
            wait_until(lambda: not port_open(17767), 18)
        return "Zephyr daemon stopped."

    def validate_zephyr(self, address):
        if not address or not address.startswith("ZEPHYR"):
            raise RuntimeError("Unlock the existing Zephyr wallet to validate its receiving address.")
        try:
            node = daemon_info()
        except OSError as error:
            raise RuntimeError("Start the Zephyr daemon in Daemons & diagnostics before preparing to mine.") from error
        if not ready(node):
            height = node.get("height") or 0
            target = node.get("target_height") or 0
            progress = f"{height:,}/{target:,} blocks" if target > height else f"height {height:,}"
            raise RuntimeError(f"The Zephyr mainnet daemon must finish synchronizing first ({progress}).")
        template = rpc(ZEPH_RPC, "getblocktemplate", {"wallet_address": address, "reserve_size": 8})
        if (template.get("status") != "OK" or template.get("untrusted") or
                not all(template.get(key) for key in ("blocktemplate_blob", "blockhashing_blob", "seed_hash"))):
            raise RuntimeError("Zephyr did not return a usable RandomX solo block template.")

    def stop_monero(self, address):
        with action_lock():
            self.validate_zephyr(address)
            if not running(MONERO_MINER) or not profile_summary(XMR_API, "127.0.0.1:18081"):
                raise RuntimeError("The MEGATRON Monero service could not be verified.")
            ctl("stop", MONERO_MINER)
            wait_until(lambda: not port_open(18088) and not local_xmrig_running())
        return "Local Monero miner stopped. Start Zephyr when ready."

    def start_zephyr(self, address, threads, huge_pages):
        with action_lock():
            self.validate_zephyr(address)
            if (running(MONERO_MINER) or running(ZEPHYR_MINER) or port_open(18088)
                    or port_open(18089) or local_xmrig_running() or zephyr_mining_active()):
                raise RuntimeError("Another local miner is active. Stop it before starting Zephyr.")
            if type(threads) is not int or not 1 <= threads <= len(os.sched_getaffinity(0)):
                raise ValueError("Invalid CPU thread count.")
            result = request(ZEPH_RPC + "/start_mining", {
                "miner_address": address,
                "threads_count": threads,
                "do_background_mining": False,
                "ignore_battery": False,
            })
            if result.get("status") != "OK":
                raise RuntimeError(f"Zephyr refused to start mining: {result.get('status', 'unknown status')}.")

            def verify():
                if running(MONERO_MINER) or port_open(18088):
                    raise RuntimeError("Monero started concurrently. Zephyr will stop.")
                status = zephyr_mining_status()
                return (status["active"] and status.get("address") == address
                        and status.get("threads_count") == threads and status.get("speed", 0) > 0)

            try:
                wait_until(verify, 45)
            except BaseException:
                status = zephyr_mining_status()
                if status["active"] and status.get("address") == address:
                    stop_native_zephyr()
                raise
        return "Zephyr verified: the local daemon is solo mining with RandomX."

    def stop_zephyr(self):
        with action_lock():
            if running(ZEPHYR_MINER):
                ctl("stop", ZEPHYR_MINER)
                wait_until(lambda: not port_open(18089))
            elif zephyr_mining_active():
                stop_native_zephyr()
            else:
                raise RuntimeError("The local Zephyr miner is not running.")
        return "Zephyr miner stopped."

    def monero_node(self, start):
        with action_lock():
            if start:
                if running(MONERO_NODE) or port_open(18081):
                    raise RuntimeError("A local Monero daemon is already active.")
                ctl("start", MONERO_NODE)
                wait_until(lambda: port_open(18081), 25)
                daemon_info(XMR_RPC)
            else:
                if running(MONERO_MINER) or port_open(18088):
                    raise RuntimeError("The local Monero miner is using this daemon.")
                if not running(MONERO_NODE):
                    raise RuntimeError("The existing managed Monero node was not found.")
                ctl("stop", MONERO_NODE)
                wait_until(lambda: not port_open(18081))
        return "Monero daemon started." if start else "Monero daemon stopped."

    def start_monero(self):
        with action_lock():
            if (running(MONERO_MINER) or running(ZEPHYR_MINER) or port_open(18088)
                    or port_open(18089) or local_xmrig_running() or zephyr_mining_active()):
                raise RuntimeError("Another local miner is active.")
            if not ready(daemon_info(XMR_RPC)):
                raise RuntimeError("The local Monero daemon is not synchronized.")
            ctl("start", MONERO_MINER)
            wait_until(lambda: profile_summary(XMR_API, "127.0.0.1:18081"), 45)
        return "Existing Monero miner verified."

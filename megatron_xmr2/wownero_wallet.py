"""Local Wownero wallet creation and read-only wallet access."""
import os
import re
import secrets
import socket
import subprocess
import tempfile
import time
from datetime import date, datetime
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

from .wow_attribution import found_by
from .block_alarm import new_block_rewards

from .zephyr import WalletDigest, WalletSession, launch_wallet_rpc, rpc, secret_fd, transfer_rows, wallet_in_use

ATOMIC = 10**11
WOW_DAEMON = "127.0.0.1:34568"
TOOLS = Path.home() / ".local/share/megatron-xmr2/wownero/v0.11.6.0/bin"
WALLET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
ANSI = re.compile(r"\x1b\[[0-9;]*[mK]")
WORDS = re.compile(r"[a-z]+(?: [a-z]+)+\Z")


def target_path(folder, name):
    if not WALLET_NAME.fullmatch(name) or name.endswith(".keys"):
        raise ValueError("Use a wallet name with letters, numbers, dots, underscores or hyphens.")
    target = Path(folder).resolve(strict=True) / name
    if not target.parent.is_dir():
        raise ValueError("Choose an existing wallet folder.")
    check_destination(target)
    return target


def wallet_files(wallet):
    return wallet, wallet.with_name(wallet.name + ".keys")


def check_destination(wallet):
    if any(os.path.lexists(path) for path in wallet_files(wallet)):
        raise FileExistsError("A wallet or key file already exists with that name.")


def recovery_words(console):
    lines = ANSI.sub("", console).splitlines()
    for index, line in enumerate(lines):
        if re.search(r"following 25 words can be used to recover", line):
            candidates = [line.strip() for line in lines[index + 1:] if line.strip()]
            for start in range(min(4, len(candidates))):
                group = candidates[start:start + 3]
                if [len(row.split()) for row in group] == [8, 8, 9] and all(WORDS.fullmatch(row) for row in group):
                    return " ".join(group)
    raise RuntimeError("Wownero did not provide the expected recovery phrase. Nothing was saved.")


class PendingWallet:
    def __init__(self, target, directory, phrase):
        self.target = target
        self.directory = directory
        self.phrase = phrase

    def commit(self):
        created = Path(self.directory.name) / self.target.name
        check_destination(self.target)
        cache, keys = wallet_files(self.target)
        temp_cache, temp_keys = wallet_files(created)
        os.link(temp_keys, keys)
        try:
            os.link(temp_cache, cache)
        except BaseException:
            if keys.exists() and keys.samefile(temp_keys):
                keys.unlink()
            raise

    def close(self):
        self.phrase = ""
        self.directory.cleanup()


def create_wallet(target, password, software_dir=""):
    check_destination(target)
    if not password or any(char in password for char in "\r\n\x00"):
        raise ValueError("Choose a nonempty password without line breaks.")
    binary = (Path(software_dir) if software_dir else TOOLS) / "wownero-wallet-cli"
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise RuntimeError("The Wownero wallet CLI is unavailable.")
    directory = tempfile.TemporaryDirectory(prefix=".wow-wallet-", dir=target.parent)
    try:
        staged = Path(directory.name) / target.name
        fd = secret_fd("wownero-wallet-password", password.encode("utf-8") + b"\n")
        try:
            args = [str(binary), "--offline", "--generate-new-wallet", str(staged),
                    "--mnemonic-language", "English", "--password-file", f"/proc/self/fd/{fd}",
                    "--log-file", "/dev/null", "--command", "address"]
            result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, pass_fds=(fd,), timeout=75,
                                    cwd=directory.name, env={**os.environ, "HOME": directory.name})
        finally:
            os.close(fd)
        if result.returncode or not all(path.is_file() for path in wallet_files(staged)):
            raise RuntimeError("Wownero could not create a wallet. No destination files were changed.")
        for path in wallet_files(staged):
            path.chmod(0o600)
        return PendingWallet(target, directory, recovery_words(result.stdout))
    except BaseException:
        directory.cleanup()
        raise


_wallet_lock = Lock()


@contextmanager
def wallet_connection(wallet, password, software_dir=""):
    with _wallet_lock, _open_wallet_connection(wallet, password, software_dir) as connection:
        yield connection


@contextmanager
def _open_wallet_connection(wallet, password, software_dir=""):
    if not all(path.is_file() and not path.is_symlink() for path in wallet_files(wallet)):
        raise RuntimeError("Select an existing Wownero wallet with its matching .keys file.")
    if wallet_in_use(wallet):
        raise RuntimeError("Close the other Wownero wallet session and try again.")
    binary = (Path(software_dir) if software_dir else TOOLS) / "wownero-wallet-rpc"
    session = WalletSession()
    login = ("megatron", secrets.token_hex(32))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    session.url = f"http://127.0.0.1:{port}"
    session.opener = WalletDigest(port, *login)
    session.process = launch_wallet_rpc(port, login, ["--wallet-file", str(wallet)], password,
                                        binary=binary, daemon_address=WOW_DAEMON)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and session.connected:
            try:
                address = rpc(session.url, "get_address", {"account_index": 0}, session.opener)["address"]
            except OSError:
                time.sleep(.25)
                continue
            if not isinstance(address, str) or not address.startswith("Wo"):
                raise RuntimeError("The wallet did not return a Wownero mainnet address.")
            yield session, address
            return
        raise RuntimeError("Wownero could not open the wallet. Check the password and file.")
    finally:
        session.close()


def read_wallet(wallet, password, software_dir="", refresh=False):
    with wallet_connection(wallet, password, software_dir) as (session, address):
        def read(method, params=None):
            return rpc(session.url, method, params, session.opener, timeout=25 if method == "refresh" else 4)

        warnings = []
        if refresh:
            try:
                read("refresh")
            except (OSError, RuntimeError, ValueError):
                warnings.append("Wallet scan could not finish. Showing saved wallet data.")
        balance = read("get_balance", {"all_accounts": True})
        confirmed, unlocked = balance.get("balance"), balance.get("unlocked_balance")
        if type(confirmed) is not int or type(unlocked) is not int or not 0 <= unlocked <= confirmed:
            raise RuntimeError("Wownero returned an unexpected balance.")
        height = read("get_height").get("height")
        try:
            rows = transfer_rows(read("get_transfers", {"all_accounts": True, "in": True, "out": True,
                                                       "pending": True, "failed": True, "pool": False}))
        except (OSError, RuntimeError, ValueError, TypeError):
            rows = None
            warnings.append("Transaction history unavailable.")
        return dict(address=address, balance=confirmed, unlocked=unlocked, height=height,
                    transfers=rows[:100] if rows is not None else None, warnings=warnings)

def mining_wallet_summary(unlock, since):
    from .zephyr import request

    wallet, password, software = unlock
    with wallet_connection(wallet, password, software) as (session, address):
        rpc(session.url, "refresh", {}, session.opener, timeout=25)
        balance = rpc(session.url, "get_balance", {"all_accounts": True}, session.opener).get("balance")
        if type(balance) is not int or balance < 0:
            raise RuntimeError("Wownero returned an unexpected balance.")
        data = rpc(session.url, "get_transfers", {"in": True, "all_accounts": True}, session.opener)
    def canonical_proof(block_hash):
        result = request("http://" + WOW_DAEMON + "/json_rpc", {
            "jsonrpc": "2.0", "id": "winner", "method": "get_block_header_by_hash",
            "params": {"hash": block_hash, "fill_pow_hash": True},
        }).get("result", {})
        return {} if result.get("untrusted") else result.get("block_header", {})

    rewards = {}
    for row in data.get("in", []):
        if not (row.get("txid") and row.get("height", 0) > 0 and row.get("amount", 0) > 0
                and row["txid"] not in rewards):
            continue
        block = request("http://" + WOW_DAEMON + "/json_rpc", {
            "jsonrpc": "2.0", "id": "reward", "method": "get_block",
            "params": {"height": row["height"]},
        }).get("result", {})
        if not block.get("miner_tx_hash") or block.get("untrusted"):
            raise RuntimeError("Could not verify Wownero block history.")
        if block["miner_tx_hash"] == row["txid"]:
            rewards[row["txid"]] = dict(row, found_by=found_by(block, canonical_proof))
    # The time boundary already excludes historical rewards on first use.
    identity = "WOW:" + address
    new_block_rewards([], identity)
    recent = [row for row in rewards.values() if row.get("timestamp", 0) >= since]
    today = date.today()
    blocks_today = sum(datetime.fromtimestamp(r["timestamp"]).date() == today
                       for r in rewards.values() if r.get("timestamp"))
    return {"blocks_today": blocks_today, "balance": f"{balance // ATOMIC}.{balance % ATOMIC:011d}".rstrip("0").rstrip("."),
            "last_reward": max((r.get("timestamp") or 0 for r in rewards.values()), default=None),
            "history": sorted(({"height": r["height"], "timestamp": r.get("timestamp"),
                                "found_by": r["found_by"]} for r in rewards.values()),
                              key=lambda r: r["height"], reverse=True),
            "blocks": len(rewards), "alerts": new_block_rewards(recent, identity)}

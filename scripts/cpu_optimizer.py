#!/usr/bin/env python3
"""Compare offline XMRig profiles under a Ryzen Tctl limit."""
from __future__ import annotations

import argparse
import errno
import fcntl
import json
import os
import pty
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from statistics import mean, median
from threading import Event
from pathlib import Path

HWMON = Path("/sys/class/hwmon")
CPU = Path("/sys/devices/system/cpu")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
CANCELLED = Event()
PROGRESS = re.compile(r"\bbench\s+([\d.]+)%")
RESULT = re.compile(r"benchmark finished in [\d.]+ seconds \(([\d.]+) h/s\)", re.I)


def find_xmrig() -> str | None:
    installed = sorted((Path.home() / "monero-mining").glob("xmrig-*/xmrig"))
    return shutil.which("xmrig") or next(
        (str(path) for path in reversed(installed) if path.is_file() and os.access(path, os.X_OK)),
        None,
    )


def detected_algorithm(binary: Path) -> str:
    try:
        config = json.loads(binary.with_name("config.json").read_text())
        algorithms = {pool.get("algo") for pool in config.get("pools", [])
                      if pool.get("enabled", True) and pool.get("algo") in {"rx/0", "rx/2"}}
    except (OSError, ValueError, AttributeError, TypeError):
        algorithms = set()
    return algorithms.pop() if len(algorithms) == 1 else "rx/0"


def check_cancelled() -> None:
    if CANCELLED.is_set():
        raise KeyboardInterrupt


def temperature_sensor() -> Path:
    for chip in HWMON.glob("hwmon*"):
        if (chip / "name").read_text().strip() == "k10temp":
            for label in chip.glob("temp*_label"):
                if label.read_text().strip() == "Tctl":
                    return label.with_name(label.name.replace("_label", "_input"))
    raise RuntimeError("AMD k10temp Tctl sensor is unavailable.")


def temperature(sensor: Path) -> float:
    value = int(sensor.read_text()) / 1000
    if not 0 < value < 120:
        raise RuntimeError(f"Invalid CPU temperature reading: {value:g} °C.")
    return value


def profiles() -> list[list[int]]:
    groups: dict[tuple[str, str], list[int]] = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        topology = CPU / f"cpu{cpu}" / "topology"
        key = tuple((topology / name).read_text().strip()
                    for name in ("physical_package_id", "core_id"))
        groups.setdefault(key, []).append(cpu)
    physical = [siblings[0] for siblings in groups.values()]
    if len(physical) != 8 or len({package for package, _ in groups}) != 1:
        raise RuntimeError("This sweep expects access to all eight cores of one Ryzen package.")
    siblings = [cpu for core in groups.values() for cpu in core[1:]]
    return [physical[:6], physical] + [
        physical + siblings[:count] for count in (4, 8) if len(siblings) >= count
    ]


class MinerRunning(RuntimeError):
    pass


def check_miners(binary: Path, benchmark_pid: int | None = None) -> None:
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal() or int(process.name) == benchmark_pid:
            continue
        try:
            name = (process / "comm").read_text().strip().lower()
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        if "xmrig" in name or name == binary.name[:15].lower():
            raise MinerRunning(f"XMRig is already running (PID {process.name}).")


def cooldown(sensor: Path, limit: float) -> None:
    target = limit - 5
    if temperature(sensor) <= target:
        return
    print(f"Waiting for Tctl to fall to {target:g} °C.", flush=True)
    deadline = time.monotonic() + 300
    while temperature(sensor) > target:
        check_cancelled()
        if time.monotonic() >= deadline:
            raise RuntimeError("CPU did not cool down within five minutes.")
        time.sleep(1)


def benchmark(binary: Path, directory: Path, sensor: Path, limit: float,
              algorithm: str, cpus: list[int], size: str,
              one_gb_pages: bool = False) -> tuple[float, float] | None:
    check_miners(binary)
    cooldown(sensor, limit)
    check_miners(binary)
    check_cancelled()
    config = directory / "config.json"
    config.write_text(json.dumps({
        "autosave": False, "colors": True,
        "benchmark": {"size": size, "algo": algorithm, "submit": False},
        "randomx": {"rdmsr": False, "wrmsr": False, "1gb-pages": one_gb_pages},
        "cpu": {"rx": cpus, algorithm: cpus},
        "opencl": False, "cuda": False,
    }))
    peak = temperature(sensor)
    print(f"{size} hashes · {len(cpus)} threads · CPUs {cpus}", flush=True)
    if peak >= limit:
        raise RuntimeError("CPU reached the temperature ceiling before launch.")
    # XMRig requires terminal output to retain the checksum verification color.
    master, slave = pty.openpty()
    with os.fdopen(master, "rb", buffering=0) as output:
        os.set_blocking(master, False)
        with os.fdopen(slave, "wb", buffering=0) as terminal:
            child = subprocess.Popen(
                [str(binary), "--config", str(config)],
                cwd=directory, stdin=subprocess.DEVNULL, stdout=terminal,
                stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + (3600 if size == "10M" else 600)
        pending = b""
        log = []
        confirmed_threads = False
        percent = None
        started = time.monotonic()
        next_report = started
        try:
            while True:
                check_cancelled()
                current = temperature(sensor)
                peak = max(peak, current)
                if peak >= limit:
                    print(f"Disqualified at {peak:.1f} °C.", flush=True)
                    return None
                check_miners(binary, child.pid)
                try:
                    chunk = output.read(65536) or b""
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
                    chunk = b""
                lines = (pending + chunk).split(b"\n")
                pending = lines.pop()
                for raw in lines:
                    line = raw.decode(errors="replace")
                    plain = ANSI.sub("", line)
                    log.append(plain)
                    ready = re.search(r"READY threads (\d+)/(\d+)\b", plain)
                    if ready:
                        if ready.groups() != (str(len(cpus)), str(len(cpus))):
                            raise RuntimeError(f"Requested {len(cpus)} threads but XMRig reported "
                                               f"{ready[1]}/{ready[2]}.")
                        confirmed_threads = True
                    progress = PROGRESS.search(plain)
                    if progress:
                        percent = progress[1]
                    result = RESULT.search(plain)
                    if result:
                        checksum = line.partition("hash sum = ")[2]
                        if not re.search(r"\x1b\[(?:1;32|0;32)m", checksum):
                            raise RuntimeError("XMRig did not report a verified benchmark checksum.")
                        if not confirmed_threads:
                            raise RuntimeError("XMRig did not confirm the requested thread count.")
                        if not any(f"algo {algorithm}" in entry for entry in log):
                            raise RuntimeError("XMRig did not confirm the requested RandomX variant.")
                        return float(result[1]), peak
                now = time.monotonic()
                if now >= next_report:
                    progress = f"{percent}% of hashes" if percent is not None else "Benchmark running"
                    elapsed = int(now - started)
                    print(f"{progress} · {elapsed // 60}:{elapsed % 60:02d} elapsed · "
                          f"Tctl {current:.1f} °C · peak {peak:.1f} °C", flush=True)
                    next_report = now + 2
                if child.poll() is not None and not chunk:
                    raise RuntimeError("XMRig ended before reporting a result. " + " ".join(log[-5:]))
                if time.monotonic() >= deadline:
                    raise RuntimeError("XMRig benchmark timed out.")
                time.sleep(0.5)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def live_baseline(sensor: Path, limit: float, samples: int = 30,
                  interval: int = 10) -> int:
    from megatron_xmr2.farm import local

    print("Live baseline · 5 minutes · monitoring only", flush=True)
    rates = []
    temperatures = []
    over_limit = 0
    for index in range(1, samples + 1):
        CANCELLED.wait(interval)
        check_cancelled()
        reading = local()
        current = temperature(sensor)
        temperatures.append(current)
        over_limit += current >= limit
        if reading.rate is not None:
            rates.append(reading.rate)
            rate = f"{reading.rate:,.0f} H/s"
        else:
            rate = "Hashrate unavailable"
        print(f"Live sample {index}/{samples} · {rate} · Tctl {current:.1f} °C · "
              f"peak {max(temperatures):.1f} °C", flush=True)
        if not rates and index == min(3, samples):
            raise RuntimeError("The local XMRig API has no verified hashrate samples. "
                               "Check the MEGATRON reading in the command deck.")
    print(f"Live baseline: {mean(rates):,.0f} H/s average across {len(rates)}/{samples} "
          f"valid samples · {max(temperatures):.1f} °C peak · "
          f"{over_limit} samples at or above {limit:g} °C.", flush=True)
    return 0


def worker_baseline(selection: str, samples: int = 30, interval: int = 10) -> int:
    from megatron_xmr2.farm import local, read_config, remote

    workers = read_config()["workers"]
    if selection == "all":
        sources = [("MEGATRON", local)] + [(w["name"], partial(remote, w)) for w in workers]
    elif selection.isdecimal() and int(selection) < len(workers):
        worker = workers[int(selection)]
        sources = [(worker["name"], partial(remote, worker))]
    else:
        raise RuntimeError("The selected worker is unavailable. Reopen the command deck and try again.")

    rates = [[] for _ in sources]
    peaks = [None for _ in sources]
    print("Live baseline · 5 minutes · " + ", ".join(name for name, _ in sources), flush=True)
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        for index in range(1, samples + 1):
            CANCELLED.wait(max(0, start + index * interval - time.monotonic()))
            check_cancelled()
            futures = [pool.submit(fetch) for _, fetch in sources]
            labels = []
            for i, ((name, _), future) in enumerate(zip(sources, futures)):
                reading = future.result()
                if reading.is_live():
                    rates[i].append(reading.rate)
                    rate = f"{reading.rate:,.0f} H/s"
                else:
                    rate = "hashrate unavailable"
                if reading.temp is not None:
                    peaks[i] = reading.temp if peaks[i] is None else max(peaks[i], reading.temp)
                    rate += f", {reading.temp:.1f} °C"
                labels.append(f"{name}: {rate}")
            check_cancelled()
            print(f"Live sample {index}/{samples} · " + " | ".join(labels), flush=True)

    for (name, _), values, peak in zip(sources, rates, peaks):
        average = f"{mean(values):,.0f} H/s average" if values else "hashrate unavailable"
        thermal = f"{peak:.1f} °C peak" if peak is not None else "temperature unavailable"
        print(f"{name}: {average} ({len(values)}/{samples} valid samples) · {thermal}.", flush=True)
    return 0 if any(rates) else 1


def apply_profile(binary: Path, config: Path, algorithm: str, cpus: list[int]) -> None:
    path = config.resolve(strict=True)
    if not path.is_file():
        raise RuntimeError("The selected XMRig configuration is not a regular file.")
    original = path.read_bytes()
    data = json.loads(original)
    if not isinstance(data, dict) or not isinstance(data.get("cpu"), dict):
        raise RuntimeError("XMRig configuration has no editable CPU section.")
    cpu = data["cpu"]
    if cpu.get("enabled") is False or cpu.get(algorithm) is False:
        raise RuntimeError("The selected XMRig configuration disables this CPU algorithm.")
    check_cancelled()
    check_miners(binary)
    if cpu.get(algorithm) == cpus:
        print(f"The winning CPU profile is already saved in {path}.", flush=True)
        return

    cpu[algorithm] = cpus
    updated = (json.dumps(data, indent=4) + "\n").encode()
    with tempfile.NamedTemporaryFile(prefix=".cpu-profile-", dir=path.parent,
                                     delete=False) as replacement:
        temp = Path(replacement.name)
        try:
            replacement.write(updated)
            replacement.flush()
            os.fsync(replacement.fileno())
            if path.read_bytes() != original:
                raise RuntimeError("XMRig configuration changed during installation. Retry when idle.")
            check_cancelled()
            check_miners(binary)
            with tempfile.NamedTemporaryFile(prefix="config.cpu-backup-", suffix=".json",
                                             dir=path.parent, delete=False) as backup:
                backup.write(original)
                backup.flush()
                os.fsync(backup.fileno())
            temp.chmod(stat.S_IMODE(path.stat().st_mode))
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    print(f"Saved the winning {len(cpus)}-thread profile in {path}.", flush=True)
    print(f"Previous configuration: {backup.name}", flush=True)
    print("The profile takes effect when XMRig starts with this configuration.", flush=True)


def tune_zephyr(args):
    from megatron_xmr2.coin_manager import CoinSelection
    from megatron_xmr2.zephyr import (
        ZEPH_RPC, action_lock, daemon_info, local_xmrig_running,
        port_open, ready, request,
    )
    from megatron_xmr2.zephyr_telemetry import HashrateWindow

    def rpc(endpoint, payload=None):
        data = request(ZEPH_RPC + "/" + endpoint, payload)
        if data.get("status") != "OK" or data.get("untrusted"):
            raise RuntimeError(f"Zephyr {endpoint} failed: {data.get('status', 'unknown status')}.")
        return data

    sensor = temperature_sensor()
    with action_lock():
        original = rpc("mining_status")
        address = original.get("address")
        current = original.get("threads_count")
        capacity = len(os.sched_getaffinity(0))
        if (not original.get("active") or original.get("is_background_mining_enabled")
                or not isinstance(address, str) or not address.startswith("ZEPHYR")
                or type(current) is not int or not 1 <= current <= capacity):
            raise RuntimeError("Start foreground Zephyr mining before tuning.")
        if not ready(daemon_info()) or local_xmrig_running() or port_open(18088):
            raise RuntimeError("Zephyr must be synchronized and the local XMRig miner must be stopped.")
        counts = sorted({current, *(min(capacity, n) for n in (8, 10, 12, 13, 14, 15, 16))})
        print(f"Zephyr candidate thread counts: {counts}.", flush=True)
        if not args.run:
            return 0
        if temperature(sensor) >= args.max_temp:
            raise RuntimeError("CPU is already at the temperature cutoff.")

        def start(threads):
            rpc("start_mining", {"miner_address": address, "threads_count": threads,
                                 "do_background_mining": False, "ignore_battery": False})

        def stop_owned():
            state = rpc("mining_status")
            if state.get("active"):
                if state.get("address") != address:
                    raise RuntimeError("The active Zephyr payout address changed during tuning.")
                rpc("stop_mining", {})

        def trial(threads, warmup, samples):
            check_cancelled()
            cooldown(sensor, args.max_temp)
            if local_xmrig_running() or port_open(18088):
                raise RuntimeError("Local XMRig started during Zephyr tuning.")
            print(f"Testing Zephyr at {threads} threads.", flush=True)
            start(threads)
            rates, peak = [], 0.0
            window = HashrateWindow()
            try:
                for sample in range(warmup + samples):
                    CANCELLED.wait(5)
                    check_cancelled()
                    peak = max(peak, temperature(sensor))
                    if peak >= args.max_temp:
                        print(f"{threads} threads reached the temperature cutoff.", flush=True)
                        return None
                    status = rpc("mining_status")
                    if (not status.get("active") or status.get("address") != address
                            or status.get("threads_count") != threads
                            or status.get("is_background_mining_enabled")):
                        raise RuntimeError("The Zephyr session changed during tuning.")
                    speed = status.get("speed")
                    if sample < warmup:
                        print(f"Zephyr {threads} threads · warming up {sample + 1}/{warmup} · "
                              f"peak {peak:.1f} °C", flush=True)
                    else:
                        sustained, _ = window.observe(True, threads, speed, time.monotonic())
                        if sustained is not None:
                            rates.append(speed)
                            print(f"Zephyr {threads} threads · sample {sample - warmup + 1}/{samples} · "
                                  f"{speed:,.0f} H/s reported · {sustained:,.0f} H/s median · "
                                  f"peak {peak:.1f} °C", flush=True)
            finally:
                stop_owned()
            if len(rates) < samples * 0.8 or not any(rates):
                print(f"{threads} threads did not provide enough valid hashrate samples.", flush=True)
                return None
            rate = median(rates)
            if rate <= 0:
                print(f"{threads} threads did not sustain a positive median hashrate.", flush=True)
                return None
            print(f"{threads} threads: {rate:,.0f} H/s median · "
                  f"{min(rates):,.0f}–{max(rates):,.0f} H/s observed · {peak:.1f} °C peak.", flush=True)
            return rate

        restore = True
        try:
            stop_owned()
            screened = {}
            for threads in [current, *(n for n in counts if n != current)]:
                rate = trial(threads, warmup=9, samples=9)
                if rate is not None:
                    screened[threads] = rate
            if not screened:
                raise RuntimeError("No Zephyr profile produced enough samples below the cutoff.")

            finalists = sorted(screened, key=screened.get, reverse=True)[:2]
            if current in screened and current not in finalists:
                finalists.append(current)
            print(f"Confirming Zephyr finalists: {finalists}.", flush=True)
            confirmed = {threads: [] for threads in finalists}
            for order in (finalists, list(reversed(finalists))):
                for threads in order:
                    rate = trial(threads, warmup=12, samples=12)
                    if rate is not None:
                        confirmed[threads].append(rate)
            results = {threads: min(rates) for threads, rates in confirmed.items() if len(rates) == 2}
            if not results:
                raise RuntimeError("No Zephyr profile passed both confirmation runs.")
            winner = max(results, key=results.get)
            if current in results and winner != current:
                baseline = confirmed[current]
                if results[winner] <= max(baseline) * 1.02:
                    print("The challenger did not consistently beat the current profile by 2%.", flush=True)
                    winner = current
            rate = results[winner]
            print(f"Selected Zephyr profile: {winner} threads at {rate:,.0f} H/s "
                  "(slower of two confirmation runs).", flush=True)
            if args.apply:
                check_cancelled()
                start(winner)
                selection = CoinSelection()
                profile = selection.zephyr_profile()
                selection.save_zephyr_profile(winner, profile["huge_pages"], profile["watts"])
                restore = False
        finally:
            if restore:
                stop_owned()
                if temperature(sensor) < args.max_temp and not local_xmrig_running() and not port_open(18088):
                    start(current)
                else:
                    print("Zephyr was left stopped because the original profile could not be safely restarted.",
                          file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coin", choices=("monero", "zephyr"), default="monero")
    parser.add_argument("--xmrig", help="XMRig binary path (automatically detected by default)")
    parser.add_argument("--algo", choices=("rx/0", "rx/2"),
                        help="RandomX variant (detected from local config, defaults to Monero rx/0)")
    parser.add_argument("--max-temp", type=float, default=85,
                        help="Tctl cutoff in °C (default 85, allowed 60–90)")
    parser.add_argument("--run", action="store_true",
                        help="Start CPU load. Omit for a read-only preflight.")
    parser.add_argument("--live-if-running", action="store_true",
                        help="Measure the current miner if an offline benchmark is unavailable")
    parser.add_argument("--apply", action="store_true", help="Save the winner after a successful offline benchmark")
    parser.add_argument("--config", type=Path, help="XMRig config to update (defaults to config.json beside XMRig)")
    parser.add_argument("--worker", default="local",
                        help="Local optimizer, a configured remote worker index, or all workers")
    args = parser.parse_args(argv)
    if args.apply and not args.run:
        parser.error("--apply requires --run.")
    if not 60 <= args.max_temp <= 90:
        parser.error("--max-temp must be between 60 and 90 °C.")
    try:
        if args.coin == "zephyr":
            if args.worker != "local":
                raise RuntimeError("Zephyr tuning is available on the machine running zephyrd.")
            return tune_zephyr(args)
        if args.worker != "local":
            return worker_baseline(args.worker)
        executable = shutil.which(args.xmrig) if args.xmrig else find_xmrig()
        if executable is None:
            raise RuntimeError("XMRig binary not found. Supply its path with --xmrig.")
        binary = Path(executable).resolve()
        algorithm = args.algo or detected_algorithm(binary)
        sensor = temperature_sensor()
        choices = profiles()
        print(f"Tctl {temperature(sensor):.1f} °C · cutoff {args.max_temp:g} °C · "
              f"{algorithm} · candidate thread counts {[len(cpus) for cpus in choices]}")
        try:
            check_miners(binary)
        except MinerRunning as exc:
            if not args.live_if_running:
                raise
            print(f"{exc} Measuring the current mining profile.", flush=True)
            return live_baseline(sensor, args.max_temp)
        if not args.run:
            return 0
        state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
        state = state / "megatron-xmr2"
        state.mkdir(parents=True, exist_ok=True)
        with (state / "cpu-optimizer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            from megatron_xmr2.zephyr import action_lock, port_open, request, ZEPH_RPC

            with action_lock(), tempfile.TemporaryDirectory(prefix="megatron-cpu-") as temp:
                if port_open(17767):
                    status = request(ZEPH_RPC + "/mining_status")
                    if status.get("status") != "OK" or status.get("active") is not False:
                        raise RuntimeError("Stop the native Zephyr miner before benchmarking Monero.")
                trials = []
                for size in ("1M", "10M"):
                    trials = []
                    for index, cpus in enumerate(choices, 1):
                        phase = "Screening" if size == "1M" else "Finals"
                        print(f"{phase} {index}/{len(choices)} · {len(cpus)} threads", flush=True)
                        result = benchmark(binary, Path(temp), sensor, args.max_temp,
                                           algorithm, cpus, size)
                        if result is not None:
                            rate, peak = result
                            trials.append((rate, peak, cpus))
                            print(f"{rate:,.1f} H/s · peak Tctl {peak:.1f} °C", flush=True)
                    if not trials:
                        raise RuntimeError(f"No profile passed the {size} benchmark.")
                    trials.sort(key=lambda trial: (-trial[0], trial[1]))
                    choices = [trial[2] for trial in trials[:2]]
            rate, peak, cpus = trials[0]
            print(f"Best sustained result: {rate:,.1f} H/s at {peak:.1f} °C peak.")
            print("Winning XMRig CPU profile:", json.dumps({"cpu": {algorithm: cpus}}))
            if args.apply:
                apply_profile(binary, args.config or binary.with_name("config.json"), algorithm, cpus)
        return 0
    except BlockingIOError:
        print("A CPU optimization run is already in progress.", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"CPU Optimizer: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def interactive() -> int:
    print("MEGATRON CPU OPTIMIZER")
    print("The offline benchmark requires the local miner to be idle.")
    try:
        binary = find_xmrig()
        if binary:
            print(f"Using XMRig at {binary}")
        else:
            while not binary:
                path = input("Enter the path to the XMRig executable: ").strip()
                binary = shutil.which(os.path.expanduser(path)) if path else None
                if not binary:
                    print("XMRig executable not found. Try again or press Ctrl+C to exit.")
        while True:
            algorithm = input("RandomX variant (Enter for Monero mainnet rx/0, or type rx/2): ").strip() or "rx/0"
            if algorithm in {"rx/0", "rx/2"}:
                break
            print("Enter rx/0 or rx/2.")
        args = ["--xmrig", binary, "--algo", algorithm]
        result = main(args)
        if result:
            return result
        if input("Is your local miner idle? Type START to benchmark: ").strip() != "START":
            return 0
        return main([*args, "--run"])
    except (KeyboardInterrupt, EOFError):
        return 130
    finally:
        try:
            input("Press Enter to close this window.")
        except (KeyboardInterrupt, EOFError):
            pass


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: CANCELLED.set())
    sys.exit(interactive() if sys.argv[1:] == ["--interactive"] else main())

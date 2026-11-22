#!/usr/bin/env python3
"""MEGATRON Fan Optimizer: measured A/B airflow tests with CoolerControl.

Read-only sensor monitoring. Fan curves are adjusted manually in CoolerControl.
No root permissions, hardware writes, or automatic fan overrides.
"""
import csv
import time
import json
import shutil
import subprocess
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

OUTPUT = Path.home() / ".local/share/megatron-xmr2/fan-optimizer"
INTERVAL_MS = 2000
TEST_SECONDS = 15 * 60

def cpu_temperature():
    if not shutil.which("sensors"):
        return None
    result = subprocess.run(["sensors", "-j"], capture_output=True, text=True, timeout=4)
    if result.returncode:
        return None
    data = json.loads(result.stdout)
    # Prefer AMD CPU package (Tctl/Tdie), then package temperature.
    for chip, values in data.items():
        if not isinstance(values, dict):
            continue
        if not any(tag in chip.lower() for tag in ("k10temp", "coretemp", "zenpower")):
            continue
        for label in ("Tctl", "Tdie", "Package id 0"):
            sensor = values.get(label, {})
            if isinstance(sensor, dict):
                for key, value in sensor.items():
                    if key.endswith("_input") and isinstance(value, (float, int)):
                        return float(value)
    return None

class Optimizer:
    def __init__(self, root):
        self.root = root
        self.root.title("MEGATRON • FAN OPTIMIZER")
        self.root.geometry("560x345")
        self.recording = False
        self.samples = []
        self.started_at = None
        self.timer_text = tk.StringVar(value='15:00 remaining • 00:00 elapsed')
        self.progress_value = tk.DoubleVar(value=0)
        self.label = tk.StringVar(value="Baseline • current airflow")
        self.temperature = tk.StringVar(value="CPU: waiting for sensors…")
        self.status = tk.StringVar(value="Ready • read-only monitoring")
        frame = ttk.Frame(root, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="FAN OPTIMIZER", font=("Sans", 20, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Compare identical RandomX workloads. Change one fan group at a time.").pack(anchor="w", pady=(4, 14))
        ttk.Label(frame, textvariable=self.temperature, font=("Sans", 17)).pack(anchor="w")
        ttk.Label(frame, textvariable=self.timer_text, font=("Sans", 13, "bold")).pack(anchor="w", pady=(9, 2))
        ttk.Progressbar(frame, variable=self.progress_value, maximum=100, mode="determinate").pack(fill="x", pady=(0, 5))
        ttk.Label(frame, text="Test label").pack(anchor="w", pady=(12, 0))
        ttk.Entry(frame, textvariable=self.label).pack(fill="x")
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=12)
        ttk.Button(buttons, text="Open CoolerControl", command=self.open_coolercontrol).pack(side="left", padx=(0, 8))
        self.start_button = ttk.Button(buttons, text="Start recording", command=self.toggle)
        self.start_button.pack(side="left")
        ttk.Label(frame, textvariable=self.status, wraplength=510).pack(anchor="w")
        ttk.Label(frame, text="CSV files: ~/.local/share/megatron-xmr2/fan-optimizer/", foreground="gray").pack(anchor="w", pady=(14, 0))
        ttk.Label(frame, text="Safety: leave CPU fan control and emergency thermal limits enabled.", foreground="gray").pack(anchor="w")
        self.root.after(100, self.tick)

    def open_coolercontrol(self):
        for cmd in ("coolercontrol", "coolercontrol-gui"):
            if shutil.which(cmd):
                subprocess.Popen([cmd], start_new_session=True)
                return
        # Flatpak app ID commonly used by CoolerControl.
        if shutil.which("flatpak"):
            result = subprocess.run(["flatpak", "info", "org.coolercontrol.CoolerControl"],
                                    capture_output=True, timeout=4)
            if result.returncode == 0:
                subprocess.Popen(["flatpak", "run", "org.coolercontrol.CoolerControl"], start_new_session=True)
                return
        messagebox.showinfo("CoolerControl", "CoolerControl launcher not found. Open it from your application menu.")

    def toggle(self):
        if self.recording:
            self.recording = False
            self.start_button.configure(text="Start recording")
            self.save()
            return
        if not self.label.get().strip():
            messagebox.showwarning("Test label", "Enter a name for this test.")
            return
        if cpu_temperature() is None:
            messagebox.showerror("Sensors unavailable", "Cannot read CPU package temperature. Check lm_sensors and run: sensors -j")
            return
        self.samples = []
        self.started_at = time.monotonic()
        self.progress_value.set(0)
        self.timer_text.set("15:00 remaining • 00:00 elapsed")
        self.recording = True
        self.start_button.configure(text="Stop & save")
        self.status.set("Recording • run a stable mining load for 15–20 minutes")

    def tick(self):
        if self.recording and self.started_at is not None:
            elapsed = max(0, time.monotonic() - self.started_at)
            remaining = max(0, TEST_SECONDS - elapsed)
            self.progress_value.set(min(100, elapsed / TEST_SECONDS * 100))
            self.timer_text.set(
                f"{int(remaining)//60:02d}:{int(remaining)%60:02d} remaining • "
                f"{int(elapsed)//60:02d}:{int(elapsed)%60:02d} elapsed"
            )
            if elapsed >= TEST_SECONDS:
                self.recording = False
                self.start_button.configure(text="Start recording")
                self.save()
                self.timer_text.set("00:00 remaining • 15:00 elapsed • COMPLETE")
                self.root.after(INTERVAL_MS, self.tick)
                return
        try:
            temp = cpu_temperature()
            self.temperature.set("CPU: " + (f"{temp:.1f} °C" if temp is not None else "unavailable"))
            if self.recording and temp is not None:
                self.samples.append((datetime.now().astimezone().isoformat(timespec="seconds"), temp))
                self.status.set(f"Recording {self.label.get()} • {len(self.samples)} samples • {temp:.1f} °C")
        except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
            self.temperature.set("Sensor read error")
            self.status.set(str(exc)[:120])
        self.root.after(INTERVAL_MS, self.tick)

    def save(self):
        if not self.samples:
            self.status.set("No readings collected")
            return
        OUTPUT.mkdir(parents=True, exist_ok=True)
        safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in self.label.get().strip())[:45]
        path = OUTPUT / f"{datetime.now():%Y%m%d-%H%M%S}-{safe}.csv"
        with path.open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(("timestamp", "cpu_temp_c"))
            writer.writerows(self.samples)
        vals = [temp for _, temp in self.samples]
        self.status.set(f"Saved {len(vals)} samples • avg {sum(vals)/len(vals):.1f} °C • max {max(vals):.1f} °C • {path.name}")
        self.samples = []

    def close(self):
        if self.recording:
            self.recording = False
            self.save()
        self.root.destroy()

if __name__ == "__main__":
    app = tk.Tk()
    gui = Optimizer(app)
    app.protocol("WM_DELETE_WINDOW", gui.close)
    app.mainloop()

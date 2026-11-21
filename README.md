# Megatron XMR 2.0

Independent, futuristic, single-screen command center for the existing Monero mining farm.

**Development milestone:** 2.0.0-alpha.1 — new GitHub repository and Linux desktop foundation.

The existing Megatron-XMR 0.9.x application and its miner services remain untouched. This early build is **read-only** by design; start/stop controls will only be enabled after verifying their behavior and safety.

## Install on Fedora

```bash
git clone git@github.com:danlake2012/Megatron-XMR-2.0.git ~/Megatron-XMR-2.0
cd ~/Megatron-XMR-2.0
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
bash install-launcher.sh
```

Open the new **Megatron XMR 2.0** application icon in the app menu or on the Desktop (if a Desktop folder exists). The launcher is distinct from the old Megatron-XMR launcher.

## Features in first build

- Glossy dark chromatic-glass space command interface, one main screen and expandable worker details
- Direct, read-only XMRig HTTP API telemetry for Megatron
- Read-only XMRig telemetry over SSH for Dell workers
- Accurate online status: only recently observed positive hashrates count
- Local Monero node status and block height
- Same two-step update workflow as original: **UPDATE** downloads changes; **RESTART TO UPDATE** restarts the new app without stopping mining
- Automatic 15-second update checks, with explicit Git errors
- Separate desktop icon (Monero-inspired SVG) and app menu launcher

The interface displays actual measured metrics, not invented power or temperatures.

## Architecture

`app.py` launches the PySide6 GUI. `megatron_xmr2/farm.py` reads telemetry; `megatron_xmr2/updater.py` handles Git updates; `megatron_xmr2/ui.py` renders the starship-inspired command deck.

The app never alters mining services, kernel settings or worker configurations in this milestone. Local and remote collector endpoints are restricted to localhost; remote access uses authenticated, batch-mode SSH. Default worker hosts are 192.168.1.107 and 192.168.1.167, configurable in `~/.config/megatron-xmr2/config.json`.

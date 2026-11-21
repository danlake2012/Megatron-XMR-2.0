# MEGATRON-XMR 2.0 — artwork slots

The center hologram currently renders a procedurally animated Monero coin with no external graphics dependency.

## Active replacement slot

- `assets/coin-front.png` — optional transparent PNG, preferably square 1024×1024. If present at app launch, it is drawn onto the spinning coin face. If absent, the native vector Monero emblem is shown. Keep the important content within a circular safe area.

## Planned visual placeholders (not yet wired into UI)

- `assets/command-deck-background.png` — futuristic starship environment, 16:9.
- `assets/farm-panel-overlay.png` — glass telemetry frame, transparent PNG.
- `assets/block-alert-overlay.png` — celebratory block-found effect, transparent PNG.

These are optional assets, not required files. Do not add large animated GIFs to the telemetry thread; use the Qt animation timer. No mining processes or wallet services are changed by artwork.

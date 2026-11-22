---
inclusion: fileMatch
fileMatchPattern: ["web/**/*"]
---

# Design system: "séance control room"

The spooky theme must **serve the function**. It is a professional monitoring tool first.
Every eerie effect must also carry information.

## Principles
1. **Readable first.** Dark UI with high contrast. Numbers stay sharp; never blur or animate them.
2. **The earth glows, the UI is quiet.** Light and motion are reserved for seismic events and alerts.
3. **Never color alone.** The traffic-light state always shows a color **plus** an icon **plus** a text label.
4. **Respect `prefers-reduced-motion`**: no pulsing, no glow animation, instant transitions.

## Tokens (CSS variables / Tailwind theme)
| Token | Value | Use |
|---|---|---|
| `--bg` | `#0B0B10` | app background |
| `--surface` | `#15151D` | panels |
| `--surface-2` | `#1E1E29` | raised elements, inputs |
| `--border` | `#2A2A38` | dividers |
| `--text` | `#E8E6F0` | primary text |
| `--text-muted` | `#9A97AD` | labels, units |
| `--ecto` | `#7CFFB2` | brand accent, verified events, The Medium |
| `--ecto-dim` | `#3C7A5A` | low-confidence (Bootstrap) events |
| `--tl-green` | `#3DDC84` | traffic light: green |
| `--tl-yellow` | `#FFC94D` | traffic light: yellow |
| `--tl-red` | `#FF4D5E` | traffic light: red |
| `--pressure` | `#8AB4FF` | treating-pressure series |
| `--rate` | `#C792EA` | slurry-rate series |

Check text contrast against `--bg`/`--surface`: at least 4.5:1 for body text.

## Typography
- UI: **Inter**. Numbers and units: **JetBrains Mono**, with tabular figures.
- Display font only for the "SHUT-IN" wordmark and the video title cards. Never for data.
- Always show units next to values, in `--text-muted`: `6,817 psi`, `36.4 bpm`, `Mw 1.26`.

## Layout (desktop first, minimum 1280 px; tablet is acceptable)
- **Top bar:** wordmark · stage selector · mode tabs (LIVE / FORECAST / DEBRIEF) · UTC clock · traffic light.
- **Left (≈ 25 %):** replay controls (play/pause, speed 1×–600×, scrubber with key-moment markers) and
  well/stage facts.
- **Center (≈ 50 %):** 3D event cloud (Plotly scatter3d). Well trajectory as a line, fault planes as
  translucent surfaces. Event size ∝ Mw, color = quality tier, glow fades with event age.
  Below it, synced time-series charts: treating pressure, slurry rate, event rate.
- **Right (≈ 25 %):** **The Medium** panel: alert feed, latest message, "ask" input, and tool citations
  (collapsible).

## Components
- `TrafficLight`: color + icon + label + "training thresholds" tooltip.
- `MetricCard`: label, value (mono), unit, delta, source tooltip.
- `MediumMessage`: message text, severity, cited tools (chips), timestamp (UTC).
- `KeyMomentMarker`: on the scrubber. Types: breakdown, max pressure, shut-in, largest event, TL change.

## Copy tone
- UI labels: plain engineering English.
- The Medium: calm and brief, with at most one eerie phrase per message. Example:
  "Something is still moving below. Mw {mw} at {depth_ft} ft, {elapsed} after shut-in. Traffic light → RED."
  (Every value in braces comes from a tool result. Never fill one in by hand.)

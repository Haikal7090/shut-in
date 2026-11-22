---
inclusion: always
---

# Domain facts, conventions and physics rules

## Source data (Utah FORGE 16A(78)-32, April 2022)
### Pumping telemetry: GDR 1379, Liberty Oilfield Services `.FPA` files
- Tab-separated text. Header lines start with `*`. The start timestamp is on line 3
  (`*Start date and time: 4/16/2022 9:35:57 PM`). Channel names are listed after `*Names of Data Channels:`.
- Step 1 s. 174 channels. Use: `Time (min)`, `A1: Treating Pressure` (psi), `A2: Line Pressure` (psi),
  `Slurry Rate` (bpm), `A31: Temp`. Unused channels hold large negative sentinels (about −3,800):
  treat them as missing.
- **Clock:** the hour-level check fits **UTC−5** (almost no events before pump start). The minute-level
  offset is NOT verified yet. Keep `PUMPING_CLOCK_OFFSET_H = -5` in config and add a validation test.
- Verified maxima: S1 6,135 psi / 54.8 bpm; S2 7,077 psi / 36.4 bpm; S3 7,229 psi / 35.7 bpm.

### Microseismic catalogue: GDR 1558, final GES catalogue (Dyer, Karvounis & Bethmann)
- One `.xlsx` per stage. The header row starts with `Source`. Times are **UTC**
  (`Origin Date` d/m/yyyy + `Origin Time`).
- Coordinates in **feet**, local frame: origin = ground level at well 16A wellhead, X = East, Y = North,
  Depth = TVD, positive down.
- `Location` quality tiers:
  - `L2 msmx`: visually checked → **verified** (use for 3D + plane fitting).
  - `Boot msmx`: automatic → **low confidence** (show dimmed; magnitudes approximate).
  - `Unloc msmx`: no location → statistics only, never in 3D.
  - `L2 Check`: check shot (`Status` 4) → exclude from all seismic statistics.
- Mw sentinel `-20` = missing. Counts: S1 5,264, S2 6,732, S3 24,645 events.
  Largest: S2 Mw 1.29, S3 Mw 1.26 (≈2 h after shut-in, `Boot msmx`).

### Job summaries (calibration anchors)
| | Stage 1 | Stage 2 |
|---|---|---|
| ISIP (surface) | 4,019 psi | 3,918 psi |
| Frac gradient | 0.905 psi/ft | 0.90 psi/ft |
| Volume | 4,261 bbl slickwater | 2,785 bbl |
| Other | — | breakdown 6,817 psi @ 4.7 bpm; 18/120 perfs open; perf friction 622 psi; NWB friction 638 psi |

Sanity check: with a fresh-water gradient of 0.433 psi/ft, FG 0.905 and ISIP 4,019 psi imply
TVD ≈ 8,500 ft. This is consistent with the event depths (7,500–9,100 ft).

## Physics and statistics conventions
- **Bottomhole pressure:** `p_bh = p_surface + 0.052 · ρ_ppg · TVD_ft − p_friction`.
  Default ρ = 8.4 ppg. Friction is a configurable input (default 0 during shut-in).
- **Stress state** lives in `config/stress_state.yaml`. Every value has a `source` and a
  `verification` level. Main source: Brisson & Lecampion (2026), arXiv:2604.17990, Sec. 2.2.
  Gradients: Sv 1.132 psi/ft; Shmin 0.752 psi/ft (range 0.672–0.831); SHmax 0.809–1.061 psi/ft (no
  preferred value); Pp 0.411 psi/ft (hydrostatic); SHmax azimuth N20°E ± 10° (N5–30°E).
  The regime is most likely normal faulting. Never add a stress value without a source.
- **Two σhmin scenarios (do not hide this):** the literature value (0.752 psi/ft, the default) and the
  ISIP-implied value (0.905 psi/ft, from the job reports). The ISIP is about 1,300 psi above the literature
  Shmin at the stimulation depth, and the cause is unresolved. Slip computations must accept a scenario
  argument, and the UI must let the user switch between them.
- **SHmax magnitude is uncertain:** report slip tendency over the SHmax range (min / mid / max)
  or as a band, not as a single number.
- **Validation target:** the mean microseismic plane for Stages 2–3 is strike N15°E, dip 80°
  (Brisson & Lecampion 2026). Compare the PCA planes against it.
- **Fault planes:** fit a plane per cluster of verified (L2) events by PCA. The normal is the
  smallest-variance eigenvector. Report strike/dip (right-hand rule), centroid, n_events, and a planarity
  measure. Require n ≥ 30 events.
- **Slip tendency:** `Ts = τ / σn'`, with `σn' = σn − p`. Report it against a friction coefficient μ
  (default 0.6, configurable). **ΔCFS** = Δτ − μ·Δσn' (sign convention documented in code).
- **Magnitude of completeness Mc:** maximum curvature + 0.2. **b-value:** Aki–Utsu MLE
  `b = log10(e) / (mean(M) − (Mc − ΔM/2))`, using events with M ≥ Mc. Return a bootstrap uncertainty.
- **Seismogenic index:** `Σ = log10 N(≥M) − log10 V_inj[m³] + b·M` (1 bbl = 0.158987 m³).
- **Omori (post shut-in):** `n(t) = K / (c + t)^p`, fitted to the event rate after shut-in.
- **Traffic light (training defaults, configurable):** green Mw < 0.5, yellow 0.5 ≤ Mw < 1.0,
  red Mw ≥ 1.0, measured on events in a trailing window. The UI must label this "training thresholds".

## Valid ranges (use as Hypothesis strategies and runtime guards)
- Pressure 0–15,000 psi; rate 0–120 bpm; Mw −3 to 4; depth 0–12,000 ft; b-value 0.3–3.0;
  slip tendency ≥ 0; μ 0.3–1.0.

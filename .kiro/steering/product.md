---
inclusion: always
---

# Product: SHUT-IN

**Tagline:** "The pumps stopped. The ground didn't."
**Hackathon:** Kiroween 2026, category **Frankenstein**.

## What it is
SHUT-IN is a hydraulic-stimulation control room that listens to the earth. It replays real data from the
Utah FORGE well 16A(78)-32 stimulation (April 2022, 3 stages): 1-second pumping telemetry plus a
36,641-event microseismic catalogue in 3D. A deterministic physics core computes seismic statistics,
fault slip tendency and risk forecasts. An AI copilot called **The Medium** explains the results to
operators, raises alerts, runs what-if scenarios and drafts reports.

## Who it is for
- Stimulation / completion engineers and seismic-monitoring staff (operations and training).
- Regulators and stakeholders who need a clear post-job account.

## The problem
Hydraulic stimulation can induce earthquakes (Basel 2006, Pohang 2017). The largest events often come
**after shut-in**, when operators feel safe. Our own data shows this: in Stage 3 the largest event
(Mw 1.26) occurred about 2 hours after the pumps stopped.

## Modes (priority order)
1. **LIVE (P1):** replay pressure/rate, a 3D event cloud growing in time, a configurable traffic light,
   and alerts from The Medium.
2. **Geomechanics layer (P1):** fault planes fitted to event clusters, stress from published FORGE sources (literature
   vs. ISIP-implied σhmin scenarios), and
   slip tendency / ΔCFS as functions of the current injection pressure. Shown in every mode.
3. **FORECAST (P2):** "if I pump X more bbl at rate Y, what is P(M ≥ m)?" using seismogenic index +
   Gutenberg–Richter, and Omori decay after shut-in.
4. **DEBRIEF (P3):** an annotated timeline of key moments and an auto-drafted post-job report.

P1 alone must be a complete, polished, submittable product. Do not start P2/P3 work that puts P1 at risk.

## The Medium (AI copilot persona)
- Calm, brief, slightly eerie. Never theatrical when safety is involved.
- **Every number it states comes from a tool call** and carries its source, e.g.
  "slip tendency 0.82 on Fault-3 (slip_assessment @ 18:16:36 UTC)".
- It interprets and recommends. It never computes physics in free text.
- When a tool fails or data is low-confidence, it says so plainly.
- It must work without an LLM (rule-based fallback messages) so the demo never breaks.

## Honesty rules (scientific credibility is part of the product)
- Traffic-light thresholds are **training / calibration settings, not regulatory limits**. Say so in the UI.
- Show location quality: verified (L2) vs low-confidence (Bootstrap) events must look different.
- Show the assumptions behind every stress value, with its source.
- Credit the datasets (CC-BY): DOE GDR submissions 1379 and 1558 (Dyer, Karvounis & Bethmann,
  Geo-Energie Suisse).

## Inspiration

Hydraulic stimulation can cause earthquakes, as it did at Basel in 2006 and Pohang in 2017. The riskiest moment is often after the pumps stop, because operators feel safe then. The public Utah FORGE data shows it. In Stage 3 of well 16A(78)-32, the largest event (Mw 1.26) came about two hours after shut-in. We wanted a tool that shows that moment, and does so from real data without making anything up.

The tagline came from that observation: *The pumps stopped. The ground didn't.*

## What it does

SHUT-IN replays the April 2022 stimulation as a control room, in three modes:

- **LIVE:** replays 1-second pumping telemetry and 36,641 microseismic events as a 3D cloud that grows with the clock, with a traffic light and alerts.
- **FORECAST:** answers "if I pump $V$ more barrels at rate $q$, what is $P(M \ge m)$?" It also shows Omori decay after shut-in.
- **DEBRIEF:** builds an annotated timeline and a post-job report in which every number cites the tool that produced it.

Fault planes fitted to event clusters, with their slip tendency, are shown in every mode. An AI copilot called **The Medium** explains the results and raises alerts. It works without an LLM, using rule-based messages.

## How we built it

**Physics core.** `shutin_core` is a pure Python package with no I/O inside the physics code. These are the main relations:

- Bottomhole pressure from surface pressure, with friction as an input:
$$p_{bh} = p_{surface} + 0.052\,\rho_{ppg}\,D_{TVD} - p_{friction}$$
- Slip tendency on a fitted plane, with $\sigma_n' = \sigma_n - p$ and a friction coefficient $\mu$ (default 0.6):
$$T_s = \frac{\tau}{\sigma_n'}, \qquad \Delta CFS = \Delta\tau - \mu\,\Delta\sigma_n'$$
- The b-value (Aki–Utsu), with a bootstrap uncertainty:
$$b = \frac{\log_{10} e}{\overline{M} - \left(M_c - \Delta M/2\right)}$$
- The seismogenic index, which ties the catalogue to injected volume ($V$ in m³):
$$\Sigma = \log_{10} N(\ge M) - \log_{10} V + b\,M$$
- Omori decay of the event rate after shut-in:
$$n(t) = \frac{K}{(c + t)^{p}}$$

Fault planes come from PCA on verified event clusters. The normal is the smallest-variance eigenvector, and a plane needs at least 30 events.

**Architecture.**

- FastAPI serves the results.
- An MCP server wraps `shutin_core` as tools.
- A React, TypeScript and Plotly frontend draws the 3D cloud and charts.
- Pydantic models are the single source of truth, and the TypeScript types are generated from them.

**The Medium** reads every number from an MCP tool and cites it, for example "slip tendency 0.82 (assess_slip @ 18:16:36 UTC)". The same MCP server answered our questions in Kiro while we were developing.

**Kiro.** We worked spec-first. The repo has four steering files, a spec with 12 requirements, 23 correctness properties and 29 tasks, three save-triggered hooks, and the MCP server. Hypothesis property tests check the physics. Everything is in `.kiro/` at the repo root.

## Challenges we ran into

- **Two answers for the minimum stress.** The literature value of $\sigma_{hmin}$ is 0.752 psi/ft. The value implied by the job reports' ISIP is 0.905 psi/ft, about 1,300 psi higher, and the cause is unresolved. We did not pick one. The UI lets you switch, and slip tendency is reported as a band over the uncertain SHmax range, not as one number.
- **Keeping the AI honest.** The rule is that the LLM never produces a physics number. We enforced it three ways: tools return every figure, citations are checked by a property test, and a hook watches the agent code for hardcoded or computed numbers.
- **Messy data.** Unused telemetry channels hold large negative sentinels. Magnitudes use $-20$ for "missing". Some events are check shots, some have no location, and automatic locations have only approximate positions. The UI draws verified and low-confidence events differently. Check shots are excluded from all statistics. Unlocated events are never drawn in 3D.
- **Time alignment.** The pump clock fits UTC−5 at the hour level, and we validate that against the catalogue. The minute-level offset is not verified yet, and the project says so.
- **Scope.** P1 had to be a complete product before P2 and P3 started. We only began FORECAST and DEBRIEF after the P1 checkpoint passed.

## Accomplishments that we're proud of

- **All three modes work end to end.** LIVE with the geomechanics layer, FORECAST and DEBRIEF are implemented, and 205 Python and 271 web tests pass.
- **The Stage 3 finding comes straight from the data.** The app detects shut-in at 16:16:17 UTC, and the Mw 1.26 event (18:16:36 UTC) follows 2.0 hours later.
- **No invented numbers.** Every figure the user sees comes from `shutin_core` through an API endpoint or an MCP tool, and The Medium cites the tool for each one. A report that fails the citation check is labelled as not satisfied.
- **Uncertainty is visible.** Both $\sigma_{hmin}$ scenarios, the SHmax slip-tendency band and the dimmed low-confidence events are shown instead of hidden.
- **It cannot break the demo.** The Medium falls back to rule-based messages when no LLM is available, and the replay never waits for it.
- **The Kiro workflow is part of the repo.** Steering, spec, hooks and the MCP config are committed in `.kiro/`, and the TypeScript types are generated from the Pydantic models, never hand-written.

## What we learned

- Writing the correctness properties before the code made the physics easier to trust. Hypothesis tests with the valid ranges as strategies are a good fit for formulas like $T_s$ and $b$.
- A copilot is safer when it can only report numbers a tool gave it, and when a fallback keeps the demo running without an LLM.
- Showing uncertainty (two stress scenarios, a slip-tendency band, dimmed low-confidence events) is more useful than a single confident number.
- Steering files, hooks and one shared MCP server kept the AI-assisted work consistent across sessions.

## What's next for SHUT-IN: The pumps stopped. The ground didn't.

- Verify the minute-level pump clock offset.
- Resolve the ISIP versus literature $\sigma_{hmin}$ gap.
- Add an LLM provider behind the existing adapter.

**Data credit:** DOE GDR submissions 1379 and 1558 (Dyer, Karvounis & Bethmann, Geo-Energie Suisse), CC-BY. Field stress values come from Brisson & Lecampion (2026), [arXiv:2604.17990](https://arxiv.org/abs/2604.17990), Sec. 2.2. The traffic-light thresholds are training settings, not regulatory limits.

# Kiro log

How SHUT-IN was built with Kiro. Everything in the "Evidence from the repository" sections is read
from the repo (git history, `.kiro/`, test files). "From the Kiro sessions" comes from the Kiro chat
history. The P3 entries come from the chat history of the P3 session. Nothing is filled in from memory.

## Evidence from the repository

### Timeline (git history, commit timestamps)

| Date | Commit | What landed |
|---|---|---|
| 2026-11-22 | `2289e05` | Steering files, first requirements, sourced stress config |
| 2026-11-30 | `ab48727` | Spec locked: requirements, design, tasks |
| 2026-12-01 | `843cb79` | Full P1 (LIVE + geomechanics), property-based test suites, hooks, MCP config, UI polish |
| 2026-12-03 | `d513d09` | P2 FORECAST: seismogenic index, Omori decay, MCP tool, API route, UI |
| 2026-12-04 | `23939ac` | P3 DEBRIEF: timeline, drafted report with citation checks, API route, UI |

The order follows the scope rule in `product.md`: P2 and P3 were started only after the P1
checkpoint (task 25) passed.

### Specs

- One spec, `.kiro/specs/shut-in-core/`: 12 requirements, a design with 23 numbered correctness
  properties, and 29 top-level tasks (all ticked), including P2 and P3 as marked stretch phases.
- `tasks.meta.json` is Kiro's own record of task runs. It holds execution history for 91 tasks and
  sub-tasks, 227 entries between 2026-11-30 and 2026-12-02 (UTC): 152 on the 30th, 53 on the
  1st and 22 on the 2nd.

### Steering

Four files in `.kiro/steering/`, read in every session:

| File | Rules it carries |
|---|---|
| `product.md` | Modes and priorities (P1 must stand alone), The Medium persona, honesty rules |
| `tech.md` | Stack, repo layout, "LLMs never produce physics numbers", UTC as canonical time, explicit units, pure testable core |
| `domain-physics.md` | Data formats, clock offset, stress state with two σhmin scenarios, formulas, valid ranges used as test strategies |
| `design-system.md` | Colour tokens, never colour alone, reduced motion, layout, copy tone |

### Property-based testing

- `design.md` lists 23 correctness properties (for example 2: clock conversion is offset-exact and
  reversible; 18: slip tendency follows the formula, is an ordered band and rises with pore
  pressure; 22: every number The Medium states traces to a cited tool).
- They are implemented with Hypothesis in `core/tests/` and `agent/tests/` (14 modules use it).
  Valid ranges from `domain-physics.md` are the strategies.
- `tasks.meta.json` records six property-test runs, all `passed` on 2026-12-01 (UTC): orientation
  recovery (12.3), FPA parsing (3.2), slip tendency (13.4), replay clock (22.2), catalogue parsing
  (4.3) and citation traceability (18.2).
- P2 and P3 added their own properties: forecast formulas, forecast monotonicity and report
  provenance (a report that cites tools but fails format validation is not `satisfied`).
- Current state: 205 Python tests and 271 web tests pass; `check:types` is clean.

### Hooks (`.kiro/hooks/`, all on file save)

| Hook | Watches | Action |
|---|---|---|
| `physics-pbt-guard` | `core/shutin_core/**/*.py` | runs `pytest core/tests` |
| `openapi-types-sync` | `schemas.py` and API routes | regenerates `web/openapi.json` and TypeScript types |
| `no-llm-math-guard` | `agent/**` and `mcp_server/**` | checks for hardcoded or computed physics numbers, runs `agent/tests` |

`openapi-types-sync` enforces the "types are generated, never hand-written" rule from `tech.md`;
`npm run check:types` fails if they drift.

### MCP: one server, two users

`.kiro/settings/mcp.json` registers `shutin-mcp`, which wraps `shutin_core` as tools
(`get_replay_state`, `get_seismicity`, `get_fault_planes`, `assess_slip`, `forecast_seismicity`).
Kiro can query the processed FORGE slices while coding, and The Medium calls the same server inside
the app, so both see the same numbers and every number carries its tool name.

## From the Kiro sessions (author)

Entries below come from the Kiro chat history of the sessions that created the spec and ran P1,
the property-test batch, the UI polish, the hooks and P2. P3 was built in a separate
Kiro session. The P3 entries come from the Kiro chat history of the session "Complete Tasks 28 Through 29"
(2026-12-04 UTC, Vibe mode with Autopilot).

### Key prompts

- **Requirements review against steering (`"Analyze the requirements for shut-in-core"`):** Kiro's
  requirements analysis surfaced four ambiguities: whether `v_inj_bbl` reconciles with stage maxima
  (1.4), whether both strike and dip must pass within tolerance (7.3), whether provenance listings
  are conditional on the panel existing (10.2), and whether Requirement 12.2 requires a drafted,
  valid-format report in addition to tool citations. Based on those four answers, Kiro added
  criteria 1.4a, 7.3a–b, 10.2a–c and 12.2a–c to `requirements.md` and fixed heading/section
  format errors.
- **Generating `design.md` (`"Create the design for shut-in-core"`):** Kiro generated `design.md`
  covering P1 (Requirements 1–10) in full detail and treating FORECAST (P2) and DEBRIEF (P3) as
  lighter extension points, keeping `shutin_core` pure with FastAPI and MCP sharing the same core.
  It also flagged three unreported `requirements.md` rules (4.6a post-shut-in `.FPA` stop
  handling, 8.5a post-telemetry slip-tendency band, and 7.3/7.3a 15°–80° dip bounds) for explicit
  confirmation.
- **Generating `tasks.md` (`"Create the requirements and then the design and then the tasks for shut-in-core"`):**
  Kiro left the existing `requirements.md` and `design.md` intact, generated `tasks.md` with P1
  checkpoints and stretch P2/P3 phases, and flagged open decisions before coding—most importantly
  that `t_utc = t_local + offset_h` with `-5` could shift pumping data by 10 hours if local time
  is UTC−5 (so the ingest task was set up to test both signs against real data).
- **Running the plan (`"Run all required tasks"`):** Kiro queued the 59 non-optional leaf tasks and
  ran them in dependency order, up to five at a time, each in its own task-execution sub-agent.
  Every sub-agent prompt named the requirement IDs and the files it owned, so parallel agents never
  edited the same file. Kiro stopped at each checkpoint (tasks 8, 15, 20, 25) and ran the full
  suites before going on. One task (13.1) failed on a service error before doing any work; Kiro
  checked that no partial file existed and retried it once.
- **A decision taken mid-run:** Stage 3's shut-in marker lands at 16:16:17 UTC, because the rate
  channel shows a ~3.5 bpm tail after main pumping ended at 15:55:06. With the default demo start
  (shut-in − 15 min) the demo would have opened after the pumps really stopped, so the Stage 3 demo
  start in `config/app.yaml` was changed to −25 min.
- **Property and integration tests:** `"Implement and pass tasks 3.2, 4.3, 12.3, 13.4, 18.2, 22.2
  (property tests) and 7.4, 14.4 (real-data integration tests); run pytest via
  .\.venv\Scripts\pytest.exe and npm via npm.cmd."` All eight went green with no production code
  changes. The integration test for clock alignment recomputes the check from raw frames with the
  configured −5 h offset instead of trusting the stored manifest.
- **UI polish:** four targeted changes: lower 3D marker opacity and size, fault planes in the
  `--tl-yellow` token, legend moved top-left with a reduced scene domain, the 3-column breakpoint
  moved from 1280 px to 1024 px, and key-moment seeks that land at or after microsecond origins
  (+1 ms when the timestamp has sub-millisecond digits).
- **Hooks:** `"Create three hooks: physics-pbt-guard, no-llm-math-guard, openapi-types-sync."` Kiro
  wrote the JSON and widened the matchers to accept `\` as well as `/` (Windows paths). It also
  flagged that a command hook exiting 1 (a failing pytest) is not surfaced, so the pytest run for
  `no-llm-math-guard` was put inside an agent prompt.
- **P2 (`"Implement Phase P2 FORECAST end-to-end (tasks 26.1–27)"`):** Before the UI was built, a
  review of `forecast()` found that shut-in was detected on the whole stage's telemetry, including
  frames after the replay clock. It was replaced by a causal rule: shut-in counts only if the pumps
  are off at the clock, using frames at or before the clock.
- **P3 (`"do task 28 till 29(finish)"`):** one prompt ran the rest of the plan. Kiro read `tasks.md`,
  `design.md` and the existing P1/P2 code first, then built in dependency order: the new
  `TimelineEntry` and `ReportResult` schemas, `build_timeline` in `core/shutin_core/debrief.py`,
  the report drafter and checker in `agent/shutin_agent/report.py`, the provenance property test,
  the two API routes (`GET /debrief/timeline`, `POST /medium/report`), generated types, and the
  DEBRIEF tab (`DebriefPanel`, a small Markdown parser so no dependency was added). From the first
  prompt to the final summary took about 22 minutes. Decisions in the run: the report is
  rule-based and takes every number from MCP tool results (seismicity over the whole window and
  before and after shut-in, replay state at shut-in); entries at the same instant sort key moments
  first, then traffic-light changes; the route answers 503 when The Medium is not running. The
  last full run was 205 Python tests and 271 web tests passing, `tsc -b` clean and `check:types`
  current, and tasks 28.1 to 28.4, 28 and 29 were ticked in `tasks.md`.
- **P3 follow-ups:** `"Explain what happend in P3"` returned a walk-through of the data flow
  (timeline, report, API, UI). `"when i run the demos will the P3 feature unlocked ?"` was answered
  with: yes, the DEBRIEF tab is enabled for everyone with no feature flag, but a backend that was
  already running has to be restarted to get the new routes.

### Bugs a hook caught

- None observed in the spec/P1/P2 sessions. `no-llm-math-guard` ran after the MCP envelope edits in
  task 26.4 and after the forecast fix: no findings, `agent/tests` 67 passed. `openapi-types-sync`
  regenerated the web types after the `ForecastResult` schema change (the next `gen:types` reported
  them already up to date). `physics-pbt-guard` recorded no failure.
- **P3: `no-llm-math-guard` caught hardcoded values in the first report draft.** The hook ran
  when `report.py` was created and made Kiro review it for hardcoded engineering numbers. It
  removed `(maximum curvature + 0.2)`, a constant that had been written into the report text, in
  favour of `(maximum curvature method)`, and dropped the year from `(Brisson & Lecampion 2026)`.
  Two more runs of the hook (after the next edit and after the property test was added) ended
  with no further changes, and `agent/tests` stayed green.
- **P3: the other hooks.** `physics-pbt-guard` ran twice while `debrief.py` was being written and
  recorded no failure. `openapi-types-sync` ran once when the DEBRIEF route and schemas changed,
  and the later `gen:types` check reported `openapi.json` and `api.d.ts` already up to date.

### Property tests that failed, then got fixed

- **P2 forecast formulas (task 26.3), code bug.** The check that `OmoriFit.expected_over` equals the
  integral of the fitted rate failed. Counterexample: `K = 10, c = 1.0 h, p = 0.9999999,
  t_from = 9 h, duration = 0.125 h` gave `0.12422520796350763` against `scipy.integrate.quad`
  `0.1242252286666437` (relative error `1.7e-7`). Cause: `K/(1−p)·((c+t2)^(1−p) − (c+t1)^(1−p))`
  cancels badly when `p` is near 1 but outside the `1e-9` window that switches to the log form.
  Fix: rewritten with `log1p`/`expm1`; same formula, no signature change.
- Properties 1, 4, 7, 17, 18, 22 and P2 monotonicity passed on their first run.
- **P3 report provenance, a failing check on the first draft (not a Hypothesis counterexample).**
  Running three sample drafts through the report's own citation check gave
  `every_number_cites_tool=False` and `satisfied=False` in all three, with one uncited number:
  `2022`, from the sentence "Utah FORGE 16A(78)-32 stimulation, April 2022". The code was at fault,
  not the check. The year was removed from the text, and all three drafts then returned
  `satisfied=True`.
- The P3 properties themselves (`test_p3_report_provenance.py`, 3 tests) and the unit tests
  for `build_timeline` (4) and the DEBRIEF routes (4) all passed on their first run.

\1- **P3: `SyntaxError: f-string expression part cannot include a backslash`** in `report.py` (the
  clock-offset line built a Unicode minus inside an f-string). Fixed by computing the sign in a
  variable first.

- **Chart axis in local time.** Headless-Chrome checks against the real API showed the time-series
  axis labelled in the machine's local time (7 h off on a UTC+7 machine) under a "Time (UTC)"
  title. Fixed by passing timezone-free UTC strings to Plotly.
- **Forecast look-ahead** (see P2 above).
- **Page scrolled to ~2,900 px at desktop widths.** Screen-reader-only text in the geomechanics
  panel had no positioned ancestor inside the scrolling column. Fixed with `lg:relative`; the page
  height went back to the viewport height (768 px) at 1024 and 1366 px.
- **Marker seek landed just before the event.** Microsecond timestamps were truncated to
  milliseconds, so seeking to the Mw 1.26 event showed YELLOW instead of RED. Fixed with +1 ms.
- **Example test catches:** a Scrubber test caught a marker forwarding the moment object as a second
  argument to `onSeek`; a citation-checker unit test failed on its first run because the test's
  tolerance was wrong (the checker was not changed).

### Spec-driven vs vibe coding

Facts from the sessions (rewrite or expand with your own comparison):

- The spec let Kiro run the whole P1 plan largely unattended: each sub-agent got its requirement
  IDs, the design property it had to satisfy and the files it owned straight from `tasks.md`.
- Steering rules became code directly: the valid ranges in `domain-physics.md` are the Hypothesis
  strategies, and "LLMs never produce physics numbers" became the citation checker (Property 22).
- Cost: some design signatures turned out wrong in practice and the agents documented the
  deviations rather than updating `design.md`, for example `detect_change` needed a third `t_utc`
  argument, and `ForecastResult`'s two `dict[float, float]` maps became a list of rows because JSON
  keys are strings.
- P2 reused the P1 structure: `StageRepository` as the single entry point, the `ToolEnvelope`
  pattern for the MCP tool, the generated-types pipeline and the citation key format.
- Optional property-test tasks were skipped on the first run, so property coverage arrived in a
  later pass.
- P3 ran differently from P1: it was one Vibe-mode chat with Autopilot, started with the prompt
  `"do task 28 till 29(finish)"`, not the spec task runner with parallel sub-agents. It still worked
  from the same spec. `tasks.md` gave the scope, `design.md` and the P1/P2 code gave the patterns to
  copy (the `ToolEnvelope`, the generated types, the citation checker), and the steering files set
  the rules the hooks enforced. The build took about 22 minutes end to end.
- What the spec did not cover showed up as small decisions made in the run: same-instant ordering in
  the timeline, the 503 when The Medium is not running, and which tool results the report should
  cite. They are recorded in the docstrings and the route's module comment.
- Both modes ended with the same checks (full test suites, generated-types check, ticked tasks), so
  the spec and steering gave the P3 work the same guard rails as P1.

### Not used / not applicable

- **Powers:** not used.
- **Custom agents:** none written. Tasks ran in Kiro's built-in spec workflow (task-execution
  sub-agents).
- **IDE vs CLI:** Kiro IDE, Autopilot mode.
- **MCP during development:** the `shutin` server was exercised in-process and over stdio during
  the checks for tasks 17.1, 18.3 and 26.4 (listing tools and calling them on the real FORGE
  slices).

## Known gaps (from the repo)

- The minute-level pumping clock offset is not verified (see `domain-physics.md`).
- Traffic-light thresholds are training settings, not regulatory limits.
- **Omori fit at parameter boundary:** the fit sometimes hits the `p = 3.0` upper bound (for example
  Stage 3 at `2022-04-22 00:00`), and the UI shows no warning.
- **The Medium fallback without forecast intent:** without an LLM configured, the rule-based
  fallback cannot answer what-if forecast questions.
- **`design-system.md` is stale on layout width:** it still states "minimum 1280 px", whereas the
  3-column breakpoint is now 1024 px.

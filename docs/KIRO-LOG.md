# Kiro log

How SHUT-IN was built with Kiro. Everything in the "Evidence from the repository" sections is read
from the repo (git history, `.kiro/`, test files). Sections marked **TODO (author)** need first-hand
memory of the Kiro sessions and are left blank on purpose. Do not fill them with guesses.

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

## To fill in (author)

These need your memory of the sessions. Short, specific entries are enough.

### Key prompts — TODO (author)

Prompts that changed the outcome. For each: the prompt (or a close paraphrase), what Kiro did, what
you changed afterwards.

- Requirements review against steering: _TODO_
- Generating `design.md` and locking the data contracts: _TODO_
- Generating `tasks.md` and running tasks one at a time: _TODO_
- Other: _TODO_

### Bugs a hook caught — TODO (author)

Cases where `physics-pbt-guard`, `openapi-types-sync` or `no-llm-math-guard` flagged a real problem
after a save: file, what it flagged, how it was fixed. If none, write "none observed".

- _TODO_

### Property tests that failed, then got fixed — TODO (author)

Hypothesis counterexample, the property it broke, and whether the bug was in the code or in the
property. The repo shows only passing runs, so this has to come from you.

- _TODO_

### Spec-driven vs vibe coding — TODO (author)

Your own comparison. Questions worth answering: what did the spec save or cost you, where did it
get in the way, and what would you do differently? Mention P2 and P3 specifically: they were built
after the P1 spec, so how much of the spec did they reuse?

- _TODO_

### Not used / not applicable — TODO (author)

Judges ask about Powers, custom agents and IDE vs CLI. State plainly which you used, or "not used".

- _TODO_

## Known gaps (from the repo)

- `.kiro/settings/mcp.json` auto-approves four tools and omits `forecast_seismicity`.
- The minute-level pumping clock offset is not verified (see `domain-physics.md`).
- Traffic-light thresholds are training settings, not regulatory limits.

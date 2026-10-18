# SOFA_MCP — Completed Work Log

*Last updated 2026-04-30 (Step 3 shipped + MOR-trunk dogfooding feedback)*

This file is the historical record of work that has shipped. The forward-looking roadmap lives in `docs/plan.md`; the technical specification for the `diagnose_scene` toolkit lives in `docs/specs/2026-04-26-diagnose-scene-plan-v2.1.md`. Real-world dogfooding feedback lives in `docs/feedback/`.

---

## Phase 1 — Headline workflow runs end-to-end ✅ (M1 passed)

`tri_leg_cables.py` validates, runs, and renders correctly. The headline demo is reproducible.

- gmsh dependency fix landed in `sofa_mcp/architect/mesh_generator.py`.
- `render_scene_snapshot` MCP tool shipped (`sofa_mcp/observer/renderer.py`) — auto-discovers `MechanicalObject`s, picks up sibling `OglModel` colors, runs offscreen via PyVista.
- `tri_leg_cables` PNG renders the three-legged structure deforming under cable actuation.

**M1 gate:** passed — non-SOFA reviewer can see the structure deform.

---

## Phase 2 — Cut dead surface ✅ (M2 passed)

Tool count reduced from 19 to 15 by removing dead/duplicate tools per per-item user approval.

- Removed: `math_sandbox.py`, `calibrator/`, `get_mesh_bounding_box`, `inspect_mesh_topology`.
- Each removal got explicit user approval before delete.

**M2 gate:** passed — every removal explicitly approved.

---

## Phase 6.1 — Investigative debugging toolkit (in progress)

**Framing:** the LLM agent debugs *behavioral* bugs in scenes that already run (robot doesn't move, deformation too small, position diverges). The MCP doesn't return "the bug is X." The MCP provides good probes; the agent does the reasoning. Existing tools (`run_and_extract`, `render_scene_snapshot`, `process_simulation_data`, `summarize_scene`) are partial probes; the new pieces are a sanity-report tool and a small set of targeted probes.

### Step 1 — Health Rules docs ✅ (2026-04-21)

9 Health Rules in `skills/sofa-mcp/sofa-mcp/SKILL.md`, with `references/component-alternatives.md` for fetch-on-demand alternatives. Numbering matches the SKILL.md user-facing order (1-9), which differs from the v2.1 spec's 1-12 internal traceability numbering (documented in v2.1 §1.1 changelog).

### Step 1.5 — `summarize_scene` rule enforcement ✅ (2026-04-26)

Made the 9 SKILL.md rules machine-readable: each `summarize_scene` call returns a `checks` list of `{rule, severity, subject, message}` entries.

- `sofa_mcp/architect/_summary_runtime_template.py` — runtime template with 9 per-rule check functions, two sentinel tokens for plugin map + user createScene substitution. ~690 LOC.
- `sofa_mcp/architect/scene_writer.py` — `_build_summary_wrapper` reads template, substitutes sentinels, runs in subprocess.
- `test/test_architect/test_summarize_rules.py` — 24 pytest tests (9 happy + 9 trigger + 3 edges + pair-interaction exemption + legacy booleans + 2 upstream smokes). All passing.

**Notable findings during implementation:**
- Rule 1 trigger isn't naturally falsifiable — SOFA's factory crashes during `createScene` if a class's plugin isn't loaded. Test bypasses via `SofaRuntime.importPlugin`.
- Rule 6 "FF without MO in ancestor chain" is preempted by SOFA's factory (mstate-not-found). The rule's testable value is the pair-interaction exemption (`object1`/`object2`).
- `object1`/`object2` are `Sofa.Core.Link`, NOT Data fields — must use `findLink(name).getValueString()`, not `findData(name).value`.
- Wrapper uses unique sentinel tokens (`__SOFA_MCP_PLUGIN_MAP_SENTINEL__`, `__SOFA_MCP_USER_CREATE_SCENE_SENTINEL__`) because earlier markers collided with the file's own docstring.

### Step 1.5+ — Manual LLM smoke + transport hardening ✅ (2026-04-28)

Manual smoke against 4 real third-party scenes + 6 synthesized fixtures, **first via direct function call, then via the actual MCP transport.** The transport pass surfaced a real shipping-blocker bug the function-direct path missed.

**Encoding bug found and fixed:** `tempfile.NamedTemporaryFile(mode="w")` used the locale default. The FastMCP server process resolved that to ASCII; the wrapper file contains em-dashes (U+2014) in rule messages. Every `summarize_scene` and `validate_scene` call returned an error string. Fix: `encoding="utf-8"` at `scene_writer.py:149,203`.

**numpy youngModulus hardening:** SOFA returns `youngModulus` as a length-1 ndarray, not a scalar. `float(ym)` works today but raises `DeprecationWarning` in numpy 1.25 and will be a hard error. Fixed at `_summary_runtime_template.py:575`.

**Debugging playbook for the agent:** `skills/sofa-mcp/sofa-mcp/references/debugging-playbook.md` documents the investigative loop using only tools that exist today. SKILL.md gets a 5-line pointer (matches user's "tight, not bulky" feedback). When `diagnose_scene` ships, its sanity report folds into Step 2 of the playbook.

**MCP transport regression test:** `test/test_architect/test_mcp_transport.py` spawns a real server on a free port, calls `summarize_scene` via the official MCP client SDK, and asserts envelope + checks shape + Rule 4 trigger fires. ~6s end-to-end. Catches encoding regressions, JSON-shape changes, legacy-boolean drift. Verified: temporarily setting `encoding="ascii"` makes the test fail with the exact `—`-not-encodable error.

**`SOFA_MCP_PORT` env var added** (`server.py:174`) so the test picks a free port and never collides with a dev's running server.

### Step 2 — Subprocess foundation + sanity report skeleton ✅ (2026-04-29)

`diagnose_scene` MCP tool ships end-to-end. Two-subprocess architecture: `summarize_scene` (30s budget) supplies the `anomalies` field, runner (90s budget) supplies per-step metrics on every unmapped MechanicalObject. Tempfile-based payload exchange — runner writes JSON to a path passed on argv, parent reads after subprocess exits. Both subprocess invocations decode with `encoding="utf-8", errors="replace"` to dodge the locale-default-ASCII trap that Step 1.5+ already hit.

- `sofa_mcp/observer/_diagnose_runner.py` (~280 LOC) — fixed shipped runner, debuggable from the shell (`~/venv/bin/python sofa_mcp/observer/_diagnose_runner.py archiv/cantilever_beam.py 5 0.01 /tmp/out.json`). Loads scene via `importlib.util.spec_from_file_location`. Mapped-MO predicate uses the plugin cache (mirrors `check_rule_3_time_integration`).
- `sofa_mcp/observer/diagnostics.py` (~180 LOC) — parent orchestrator. Tempfile lifecycle wrapped in `try`/`finally` with `os.remove`. JSONDecodeError + missing-file + empty-file collapse to one failure shape.
- `sofa_mcp/server.py` — `diagnose_scene` MCP tool registered (signature: `scene_path, complaint=None, steps=50, dt=0.01`). `complaint` accepted but unused in Step 2 (Step 5 playbook will wire it).
- `test/test_observer/test_diagnostics.py` — 4 cases passing in ~36s: happy path on cantilever_beam, Rule 4 anomaly lift, runner-timeout (`time.sleep(200)` fixture, monkeypatched 5s budget), `createScene`-raises (explicit `RuntimeError("intentionally broken for test")`).
- `test/test_architect/test_mcp_transport.py` — extended with a `diagnose_scene` round-trip over real MCP transport.

**Smoke verification on cantilever_beam.py:** `success: true`, `nan_first_step: null`, `max_displacement_per_mo = {"/root/beam": 12.85}`, `max_force_per_mo = {"/root/beam": 54388.5}`, 9 anomalies (all `ok` severity), `scene_summary.actuators_only: false`. End-to-end including warm SOFA cold-start ≈4-6s.

**Out of Step 2 scope, deferred to Step 3:** `printLog` toggling on solver classes, §6.A runtime smell tests, §6.B stdout regex, §6.C structural checks, log truncation. `init_stdout_findings` returned as `[]` placeholder.

### Step 3 — Smell test catalog ✅ (2026-04-30)

Six rules ship + printLog activation + log truncation, per the plan-mode design at `~/.claude/plans/cosmic-bubbling-salamander.md` (review trimmed 22 spec rules to 6). Two commits, each independently green:

**Commit 1 — runner extensions** (`d313d32`):
- `_diagnose_runner.py` ~+170 LOC. Pre-init walk runs §6.C `multimapping_node_has_solver` (plugin attribution + `endswith("MultiMapping")` filter, strictly node-local; verified against `MechanicalIntegrationVisitor.cpp:71`) and toggles `printLog=True` on constraint solvers, ODE solvers, animation loops, and constraint corrections. Predicate is two-tier: plugin attribution (primary) with class-name suffix fallback for core-builtin classes not in the plugin cache (e.g., `DefaultAnimationLoop`). The fallback only fires when the class is absent from `_PLUGIN_FOR_CLASS`, so `SparseLDLSolver` (linear, in-cache) is correctly excluded.
- Post-init capture: per-MO initial bbox extent (`extents_per_mo`), constraint-solver `maxIterations` (`solver_max_iterations`); per-step capture of `currentIterations` (`solver_iterations`) and QP `objective` (`objective_series`).
- Failure-path preservation: `_empty_payload()` skeleton populated in-place; `main`'s except writes whatever was filled, so structural anomalies and printLog state survive an init or animate Python exception.
- Test fixtures land alongside: `multimapping_with_solver.py`, `qp_infeasible.py`. 4 new tests (call runner subprocess directly).

**Commit 2 — parent smell tests + truncation** (`8c83055`):
- `diagnostics.py` ~+170 LOC. Five pure functions: `_check_excessive_displacement` (10× warn / 100× err two-tier), `_check_solver_iter_cap_hit` (NNCG/BGS path; CG/LCP regex deferred), `_check_inverse_objective_not_decreasing` (window=5; relative+absolute tolerance with at-optimum guard `obj[-1] > 1e-6`), `_check_qp_infeasible_in_log` (regex with `match_count`), `_truncate_log` (5KB head + 25KB tail). Orchestrator runs smell tests on full pre-truncation log, lifts §6.C anomalies on both success and failure paths, then truncates.
- `excessive_displacement.py` and `iter_cap_hit.py` fixtures land alongside.
- 13 pure-fn unit tests + 4 integration tests + 2 MCP transport extensions (clean-scene no-false-positives + multimapping slug surfaces over JSON-RPC).

**Prerequisite (verified before commit 1):** built `qp_infeasible.py` (CableActuator with inverted force bounds: minForce=100, maxForce=-100). Empirically confirmed `QP infeasible` appears 10× in `solver_logs` for 5 steps **without** printLog activation — SOFA emits it via `msg_warning`/`msg_error` from `QPInverseProblemImpl` (qpOASES rejection paths), bypassing the printLog gate. §6.B.2 has signal independent of printLog activation.

**Empirical fixture calibration:**
- `excessive_displacement.py`: 50mm beam free-falling under gravity, dt=0.1, 5 steps. Lands at 1472mm displacement / 50mm extent = 29.4× — squarely in the warning band, no NaN. No threshold tuning required.
- `iter_cap_hit.py`: NNCG with `maxIterations=2, tolerance=1e-12` plus a `CableConstraint` that creates Lagrangian constraints. Every step hits the cap (5/5).

**Smoke verification on archiv/:** cantilever_beam.py, tri_leg_cables.py, prostate.py, prostate_chamber.py — zero smell-test fires across all four (no false positives).

**Test counts:** `test_diagnostics.py` grew from 4 → 25 tests; `test_mcp_transport.py` from 2 → 3. Full repo `pytest test/`: 72 passing, 8 pre-existing Phase-5 failures (test_scene_writer.py + test_stepping.py contract drift, unrelated to Step 3).

---

## Phase 6.3 #4 + #5 — `verbose` flag for log compaction ✅ (2026-04-30)

Lifted ahead of Phase 6.1 Step 4 because every long debug session was paying ~30-50K tokens of `solver_logs` noise per `diagnose_scene` call (worst per-call token cost in the kit; ~30-40% of the dogfood session's MCP tokens). Plan at `~/.claude/plans/cosmic-bubbling-salamander.md`.

- `sofa_mcp/_log_compact.py` (new, ~95 LOC): `compact_log(text, *, tail_lines=20) -> (text, dropped)`. Hybrid allowlist + tail-anchor filter, multi-line traceback state machine. Allowlist: `[ERROR]/[WARNING]/[FATAL]/[DEPRECATED]/[SUGGESTION]`, plugin loads, convergence/iterations/residual lines, `QP infeasible`, traceback markers, runtime-template sentinels.
- `validate_scene` and `summarize_scene` accept `verbose: bool = False`. Validate's `SUCCESS:` sentinel now extracted+stripped (mirrors summarize's `SCENE_SUMMARY_JSON:` pattern) — removes a noise line from every successful response.
- `diagnose_scene` accepts `verbose: bool = False`. Smell tests scan the full pre-compaction log; compaction runs after, then head/tail char truncation. Response carries `log_lines_dropped: int` when filtering happened.
- `server.py` MCP wrappers pass `verbose` through; SKILL.md documents the flag.
- 14 pure-function unit tests in `test/test_log_compact.py`; 1 integration test in `test_diagnostics.py` (verbose vs. compact comparison on cantilever_beam); 1 transport test in `test_mcp_transport.py`. Full affected suite: 45 tests passing.

**Empirical ratio on cantilever_beam (steps=20, dt=0.01):** verbose=True 30748 chars / 59 visible lines, verbose=False 7070 chars / 35 lines, dropped=459. **4.35× cut on a non-stiff scene** that doesn't exercise EulerImplicitSolver f-vector dumps; cut expected closer to the user's reported ~10× on stiff scenes (e.g., the MOR-trunk dogfood scene).

---

## Phase 6.3 #1 + #2 — Rule 7 false positives + write_scene UTF-8 ✅ (2026-05-02)

Two field-feedback bugs from the MOR-trunk dogfood session, fixed in
two commits.

- **`write_scene` UTF-8** (`6bbe028`): now opens its output file with
  `encoding="utf-8"`. Same pattern that already landed at
  `scene_writer.py:149,203` for the validate/summarize tempfiles.
  Test forces `LC_ALL=C` to reproduce the locale-ASCII fallback the
  FastMCP server hits in production.
- **Rule 7 false positives** (`14b9f8b` + `103895f` follow-up):
  `_summary_runtime_template.py` adds `_resolve_topology_filename`,
  which detects `MeshTopology(src='@loader')` paired with a sibling
  mesh loader (class name ends with `Loader`) and reads the loader's
  `filename`. SOFA's Python API does not expose the `src` link via
  `findLink`, so sibling-scanning is used instead — the canonical
  `MeshVTKLoader` + `MeshTopology` pattern is fully covered. Resolves
  both rule-7 false positives reported by the user (4: `TetrahedronFEM`
  with loader-fed `MeshTopology`; 5: `BarycentricMapping` whose parent
  uses the same pattern). Test fixtures use `meshes/prostate.vtk`. The
  follow-up commit narrows a too-broad `try/except` per code review.

Residual gap: `src="@../path/to/loader"` cross-node references are
not resolved (sibling-scan is same-node only). The canonical SOFA
pattern uses same-node loaders, so this is acceptable; flagged for
future work if a real scene hits it.

---

## Files created during completed work

- `sofa_mcp/architect/_summary_runtime_template.py` (Step 1.5 runtime, ~690 LOC)
- `sofa_mcp/observer/_diagnose_runner.py` (Step 2 subprocess runner, extended in Step 3, ~450 LOC)
- `sofa_mcp/observer/diagnostics.py` (Step 2 parent orchestrator, extended in Step 3, ~360 LOC)
- `test/test_architect/test_summarize_rules.py` (24 tests)
- `test/test_architect/test_mcp_transport.py` (transport regression — summarize + diagnose, 3 tests)
- `test/test_observer/test_diagnostics.py` (25 tests after Step 3)
- `test/test_observer/fixtures/{qp_infeasible,multimapping_with_solver,iter_cap_hit,excessive_displacement}.py` (Step 3 trigger fixtures)
- `skills/sofa-mcp/sofa-mcp/references/debugging-playbook.md` (agent-facing investigative guide)
- `docs/specs/2026-04-26-diagnose-scene-plan-v2.1.md` + `docs/specs/diagnose-scene-research/*` (12 rule-review files)
- `sofa_mcp/observer/renderer.py` (Phase 1)

## Files modified during completed work

- `sofa_mcp/architect/scene_writer.py` — sentinel substitution wiring + `encoding="utf-8"` on tempfiles
- `sofa_mcp/server.py` — `SOFA_MCP_PORT` env var; `diagnose_scene` tool added (Step 2); tool registrations trimmed during Phase 2
- `skills/sofa-mcp/sofa-mcp/SKILL.md` — debug-workflow pointer; Health Rules numbered 1-9
- `sofa_mcp/architect/mesh_generator.py` — gmsh fix (Phase 1)

---

## Effort actuals (retrospective)

- Phase 1: ~half a day
- Phase 2: ~1 hour
- Phase 6.1 Step 1: docs only, ~half day
- Phase 6.1 Step 1.5: **~1 day** (vs estimated half day; ~690+600 LOC vs estimated 170+250 — over-estimate explained by per-rule helpers, link-vs-data field handling, and full-scene fixtures)
- Phase 6.1 Step 1.5+: encoding fix + playbook + transport test, ~half day
- Phase 6.1 Step 2: ~half a day (matched estimate; ~460 LOC impl + ~120 LOC tests, slightly under the ~440+~100 plan budget)
- Phase 6.1 Step 3: ~half a day (under estimate; ~340 LOC impl + ~280 LOC tests = ~620 vs plan budget ~430. Test fixtures + uniform-shape failure paths cost more than the plan accounted for; smell-test logic itself was lighter than expected)

---

## Milestones passed

- **M1 — Headline workflow renders correctly** ✅ (after Phase 1)
- **M2 — Deletion approval** ✅ (before Phase 2)

---

## Real-world dogfooding events

- **2026-04-30 — MOR-trunk authoring session.** Used the MCP from a separate Claude Code session in `~/workspace/sofa` to author a 4-cable soft-trunk scene for kPCA Model Order Reduction work (final output `~/workspace/MOR/scene/trunk/trunk.py`, 100 steps, 113mm tip displacement, no NaN). Net assessment: **net positive** — `validate_scene` and `diagnose_scene` together caught a `GenericConstraintSolver` v25.12 deprecation + verified physics in two calls, work the user estimated at ~5 manual cycles otherwise. Surfaced 7 concrete bugs / friction points (3 real bugs, 2 false-positive Rule 7 paths, 3 ergonomic gaps) — full report at `docs/feedback/feedback_2026-04-30_mor_trunk_session.md`, prioritized punch list folded into `docs/plan.md` Phase 6.3.

- **2026-06-19 — trunk_hyper FOM instability debug (round 1).** Hyperelastic trunk that segfaulted in runSofa and diverged under gravity. Used the MCP after ~2 h manual bisection. Four friction items; shipped 2026-06-30 as `fe78335` (rule_6 `mstate` exemption, `diagnose_scene(env=...)`, `displacement_series`, `compact_log`); `min_element_volume` series deferred. Report: `docs/feedback/feedback_2026-06-19_trunk_hyper_diagnose.md`.
- **2026-07-10 — trunk_hyper (round 2).** `diagnose_scene` called "the workhorse"; `env` override and log compaction judged well. New items: 400-step run hit the 90 s runner budget with no override or job mode; a rule_6 clamp-node flag (unverified against the June fix); `dt` precedence undocumented. Folded into `docs/plan.md` Phase 6.4; the timeout ask maps to Phase 7 (FastMCP 4 Tasks). Report: `docs/feedback/feedback_2026-07-10_trunk_hyper.md`.
---

## Phase 6.1 Step 4 — Probe library (high-leverage pair) ✅ (2026-05-02)

Two new MCP probes that close the "instrument or modify" rows of the
debugging playbook:

- **`enable_logs_and_run`** (`10bda27` + `5d67ab9`) — toggle
  `printLog=True` on objects matching user-supplied `log_targets`
  (class names or node-path fragments), animate for N steps, return
  captured stdout filtered through `compact_log`. The agent uses this
  to see what a specific solver, mapping, or constraint says at
  runtime after `diagnose_scene` flags an anomaly.
- **`perturb_and_run`** (`098c96a` + `09a8b00`) — apply Data-field
  overrides specified as `{"/path": {"field": value}}` before init,
  animate for N steps, return per-MO metrics in the same shape as
  `diagnose_scene`. Foundational to "modify minimally, re-measure,
  falsify" hypothesis testing. Path can be an object path (single
  object) or a node path (fans out across the node).

Both probes share a runner (`sofa_mcp/observer/_probe_runner.py`) that
dispatches by `--mode` argv. Parent orchestrator at
`sofa_mcp/observer/probes.py` mirrors `diagnostics.py` (tempfile
lifecycle, JSON-based subprocess invocation, `compact_log` integration).

**Plan-code bugs caught during implementation:**
- `_resolve_node_at_path` needed longest-prefix match (first-match
  produced wrong residuals).
- SOFA scalar Data fields are 1-element numpy arrays, not Python
  scalars; assigning a bare `100.0` raises TypeError. Wrap in
  `[value]` on TypeError.
- `numpy_array or []` raises ambiguous truth-value; use explicit
  `if raw is not None` checks.
- `_capture_metrics` takes `root` directly rather than reaching
  through `mos[0][1].getContext()`.

**Scope cut from spec v2.1 (user-confirmed 2026-05-02):**
`compare_scenes` (~200 LOC) and `scan_init_stdout` (~50 LOC) are
deferred. The four M5 fixtures don't strictly need them; if Step 5
surfaces a case where they're required, they get their own plan.

**Tests:** 5 integration tests in `test/test_observer/test_probes.py`
covering class-name targets, unmatched targets, default log
compaction, youngModulus perturbation effect on
`archiv/cantilever_beam.py`'s `HexahedronFEMForceField` (path
`/root/beam/FEM`), and unmatched-path reporting.

---

## Phase 6.1 Step 5 — E2E fixtures + M5 gate (automated half) ✅ (2026-05-02)

Four deliberately-broken fixtures in `test/test_observer/fixtures/`,
plus an automated regression net in `test/test_observer/test_diagnose_e2e.py`:

- **`m5_cables_unactuated.py`** — `tri_leg_cables` variant with
  `CableConstraint(value=0)`. NO anomaly fires. Test asserts low
  `max_displacement_per_mo` and that `perturb_and_run` with restored
  value produces ≥3× larger displacement on the perturbed leg. Tests
  the data-driven hypothesis path (the agent-reasoning part is
  manual).
- **`m5_units_mismatch.py`** — `gravity=[0,-9810,0]` (mm/g/s) with
  `youngModulus=5e9` (SI-Pa scale). Rule 9 fires at warning.
- **`m5_missing_collision.py`** — `TriangleCollisionModel` on a body
  without the 5-cluster pipeline at root. Rule 8 fires at error.
- **`m5_broken_mapping.py`** — `BarycentricMapping` in a child whose
  parent has only a bare `MeshTopology` (no filename, no loader, no
  shell FEM). Rule 7B fires at error.

**Tests:** 4 new E2E cases in `test_diagnose_e2e.py`; 80 total green
across `test_log_compact + test_diagnostics + test_summarize_rules +
test_mcp_transport + test_probes + test_diagnose_e2e`.

**M5 manual gate** at `docs/specs/2026-05-02-m5-gate.md` — strict
grading: every fixture must clear three binary criteria (right
anomaly read, plausible hypothesis, right probe call). Awaits user
verification; once passed, M5 closes Phase 6.1.

**Spec deviation:** v2.1 §Step 5's playbook table referenced smell
tests we never shipped (`actuator_lambda_zero`, `child_only_motion`,
etc.) and probes we deferred (`compare_scenes`). The fixtures here
are derived from the actual diagnostic surface; the M5 doc explicitly
supersedes the v2.1 fixture table.

## Phase 6.3 #8 — `render_scene_snapshot` mesh geometry ✅ (2026-05-02)

Replaced the "MO points → Delaunay-3D → convex hull on failure" pipeline with explicit-triangle rendering. The renderer now does two-pass discovery:

1. **Visual models** — every `OglModel` / `VisualModelImpl` is rendered using its own `position` + `triangles` Data fields (or `quads` decomposed into triangles, when `triangles` is empty). Color comes from the visual model's own `color` Data when set.
2. **Topology fallback** — for nodes not covered by pass 1, a sibling topology container's triangles/quads are used with the MO's position. Lets simple scenes without an OglModel still render properly.
3. **Point-cloud final fallback** — only if neither pass produced any geometry, every unmapped MO is drawn as a point glyph cloud. The renderer never builds a convex hull.

Cable subnodes (sparse MOs with no surface) are filtered naturally: they're not visual models and they have no triangle topology, so they only show up if nothing else rendered — which doesn't happen for any real scene.

**Empirical confirmation:** `archiv/tri_leg_cables.py` exposed `position=44 triangles=102 quads=51` per OglModel after init+animate, matching the expected leg surface. Render of the same scene now shows three distinct deformed legs with visible surface mesh (vs. three convex-hull blobs before); the actuated leg is clearly bent toward the common pull point.

**Tests:** `test/test_observer/test_renderer.py` — asserts `tri_leg_cables` renders exactly 3 visual models (one per leg, cables excluded), and a topology-only fixture (`render_no_visual_fallback.py`) renders without hull or crash. Total adjacent-suite count: 82 passed.

**SKILL.md:** added a one-liner pointing agents at OglModel as the renderer's primary input.

## Phase 6.2 — Inverse-problem authoring (no new tool) ✅ partial (2026-05-02)

Closed the "headline demo" deliverable without adding a new MCP tool. The existing toolkit (`validate_scene`, `diagnose_scene`, `render_scene_snapshot`, plus Rule 5B + the `inverse_objective_not_decreasing` and `qp_infeasible_in_log` smell tests) already handled the inverse case end-to-end; what was missing was *authoring guidance* and a working example.

**Three artifacts shipped:**

1. **`archiv/tri_leg_inverse.py`** — three cable-actuated legs solving an inverse-position problem. Each leg has a `CableActuator` (replaces the forward `CableConstraint`) and a `PositionEffector` whose goal is a per-leg `MechanicalObject` placed asymmetrically (inward offsets 25/18/12 mm). `QPInverseProblemSolver` at root finds the cable forces that move each tip toward its goal. Visually informative because the three legs deform to three different amounts. Goal subnodes follow the canonical SOFA pattern (`EulerImplicitSolver(firstOrder=True)` + `CGLinearSolver` + `UncoupledConstraintCorrection`) so Rule 3 doesn't fire on their unmapped MOs.

2. **SKILL.md "Workflow: authoring inverse-problem scenes" section** — the four-switch recipe (plugin, solver, constraints→actuators, effector+goal). Points the agent at `search_sofa_components('Effector')` for picking the right effector by goal shape, not from a hardcoded list (principle over enumeration).

3. **`references/component-alternatives.md`** — replaced the flat 25-class enumeration with a targeted forward↔inverse pair table (6 forward constraints with their inverse counterparts) plus a callout of the inverse-only components (force, volume, parameter-identification). Dropped 9 components per user pruning (SurfaceSlidingConstraint et al.).

**Tests:** `test/test_observer/test_inverse_authoring.py` — `validate_scene` clean; `diagnose_scene(steps=80)` reports no `inverse_objective_not_decreasing` and no `qp_infeasible_in_log`. Visual M6 sign-off is manual.

**Why no MCP tool:** a `run_inverse_problem` wrapper would have been thin — same scene-load + animate path as `validate_scene`, with no inverse-specific capability the diagnostic surface didn't already provide. Confirmed as over-engineering on 2026-05-02.

**Spec deviation from the original plan:** the original `docs/plan.md` Phase 6.2 listed "Add `run_inverse_problem` MCP tool" as the deliverable. The 2026-05-02 portfolio-first reordering reframed M6 as "the agent authors and runs inverse scenes correctly using existing tools" — which closes the same milestone with strictly less code and zero new public surface.

## M5 subagent dry-run (informal pre-check, 2026-05-02)

Before the real M5 manual gate, we ran an informal sanity check: dispatched four general-purpose subagents in parallel, one per `m5_*.py` fixture. Each subagent was told to read `SKILL.md` from the file path, debug the scene via `diagnose_scene` + probes (called as Python imports — no MCP server), and explain its full reasoning chain. Results from each subagent are in the conversation history.

**Caveat on test fidelity:** subagents got the SKILL handed to them via Read; a fresh Claude Code session has to discover the SKILL via the slash-command system. The dry-run is therefore slightly easier than the real M5 — it tests "given the SKILL contents, does the agent reason correctly?" not "does the SKILL get loaded properly in the first place?"

**Outcome:** the user reviewed the four transcripts and judged them reasonable but did not formally grade per the rubric. The dry-run is a useful prior — the diagnostic surface clearly produces signals capable of driving correct reasoning.

## M5 + M6 closed via dogfooding (2026-05-02)

Both manual gates closed without going through their formal rubrics. **M5** (Phase 6.1) passed because the user has been using the diagnostic toolkit (`diagnose_scene`, `enable_logs_and_run`, `perturb_and_run`) in real authoring sessions outside the four `m5_*.py` fixtures and it's been working — which is the bar that actually matters. The 4-fixture rubric at `docs/specs/2026-05-02-m5-gate.md` remains as a reference artifact. **M6** (Phase 6.2) passed because the user opened `/tmp/tri_leg_inverse.png` and confirmed three legs reach three goals.

Phase 6.1 closes. Phase 6.2 closes. Next code work is Phase 5 (LICENSE + CI + the two broken test files in `§5.5`).

## Phase 5 — Test hygiene ✅ partial (2026-05-02)

Cleared the seven pre-existing failures so `pytest test/` is green for the first time. Three test files were stale relative to production-code drift; production behavior was correct, the tests were chasing yesterday's contract.

- **`test/test_observer/test_stepping.py`** — `run_and_extract` renamed its result key `sample_data` → `data_preview` at some point. Three assertion sites updated.
- **`test/test_architect/test_scene_writer.py`** — full rewrite. The old contract took `def add_scene_content(rootNode):` and the writer auto-renamed it to `createScene`; the current contract requires `def createScene(rootNode):` directly (per `_build_scene_source` in `sofa_mcp/architect/scene_writer.py:30`). Six tests were exercising the dead path. Rewrote with a single shared `MINIMAL_SCENE` constant. Also re-keyed the `summarize_scene` checks assertion: shape moved from `{"name": "has_mechanical_object", ...}` to `{"rule": "rule_1_plugins", "severity": "ok", ...}` when Step 1.5 wired the Health Rules into the runtime evaluator (Phase 6.1 Step 1.5). Test now asserts the nine `rule_*` slugs are all present.
- **`test/test_architect/test_component_query.py::test_search_sofa_components_unavailable`** — `search_sofa_components` migrated from the live SOFA factory to `plugin_cache.load_plugin_map()` as the primary lookup, with the live factory only as a fallback. The old test mocked `Sofa.Core.ObjectFactory` to return an empty class list, but that mock no longer intercepts the real path. Repointed to `patch('sofa_mcp.architect.plugin_cache.load_plugin_map')` + the live-factory fallback. Note: the `from . import plugin_cache` inside the function means the canonical-source path is what unittest.mock can resolve — patching `sofa_mcp.architect.component_query.plugin_cache.X` raises AttributeError because the local import never lives at module scope.

**Outcome:** `~/venv/bin/python -m pytest test/` → `113 passed in 59.61s`. No production-code changes; this was pure test maintenance.

**Still pending in Phase 5:** LICENSE (MIT), CONTRIBUTING.md, `.github/ISSUE_TEMPLATE/bug.md`, `pyproject.toml` author/SOFA-version comment. CI workflow skipped — would require a SOFA-built runner image (~10 min per CI run), out of scope for portfolio v0.1.

## Phase 6.4 round 1 — trunk_hyper June feedback ✅ (2026-06-30)

Commit `fe78335` on `feature/trunk-hyper-feedback-2026-06-19` (unmerged as of 2026-09-02). `rule_6_forcefield_mapping` exempts force fields wired via an explicit `mstate` link (regression tests: explicit mstate, ancestor walk). `diagnose_scene(env={...})` merges over the server environment for both summarize and runner subprocesses. `displacement_series` per MO with `null` for non-finite steps. `compact_log` collapses identical-line runs into `… (×N)`, byte-exact. `regularizationTerm` win recorded as a principle-shaped hint in the debugging playbook, not a symptom→fix row. 13 files, +357/−17.

## Research note — MCP 2026-07-28 spec + FastMCP 4 (2026-09-02)

Checked online for the July 10 timeout ask. Spec 2026-07-28 moved long-running work into the `io.modelcontextprotocol/tasks` extension (poll-based `tasks/get`). FastMCP 4.0.1 (2026-09-01) ships it as `@mcp.tool(task=True)` with legacy-client fallback to blocking. Claude Code client timeout is ~28 h by default and auto-backgrounds calls >2 min, so the reporter's wall was our `RUNNER_TIMEOUT_S = 90`. Plan: Phase 6.4 #1 tier 1 (`timeout_s` param) now, Phase 7 (upgrade + task mode) next. Sources in the 2026-09-02 session transcript; spec blog `blog.modelcontextprotocol.io/posts/2026-07-28/`, FastMCP docs `gofastmcp.com/servers/tasks`.

## Phase 6.4 round 2 + Phase 7 step 1 ✅ (2026-09-03)

Branch `feature/trunk-hyper-round2` off main (main fast-forwarded to the June work first).

- `0eafd79` — `timeout_s` (default 90, `<= 0` raises) on `diagnose_scene`, `enable_logs_and_run`, `perturb_and_run`; timeout message names the knob. `dt` precedence (argument wins, goes straight to `Sofa.Simulation.animate`) documented in docstrings and a new SKILL.md subsection. Two regression tests. rule_6 clamp-child report closed without a rule change: the existing child-node test already covers it.
- `c82a20f` — FastMCP 3.0.2 → 4.0.2 with `[tasks]` extra (mcp 2.1.1, fastmcp-tasks 4.0.2). Zero server-code changes. Transport test adapted to the two-stream client. 140/140 green. Server started on :8000 and `server_status` round-tripped through the mcp 2.x client.

Gate for Phase 7 step 2: user reconnects from Claude Code and confirms the 17 tools appear.

## Phase 7 steps 2-4 + rule_6 root cause ✅ (2026-09-03)

- `ab34a8f` — `TasksExtension` registered; `diagnose_scene`, `enable_logs_and_run`, `perturb_and_run` run as MCP background tasks in optional mode (legacy clients block as before). `server_status.runs_in_flight` lists executing runs. Over HTTP with the FastMCP client: task accepted in ~10 ms, polled to completion. 2 new tests.
- **M7 (client half):** the reporter's `~/workspace/MOR/scene/trunk_hyper/trunkHyper.py`, 400 steps, MooneyRivlin, submitted as a task: result in 15 s, 400-entry displacement series, no NaN, gravity sag 183 mm. No timeout.
- **rule_6 was a real bug**, found because the M7 run flagged `/root/Trunk/fixed`. The morning closure ("existing test covers it") was wrong: the test passed by id() reuse luck. `_build_parent_map` keyed by `id()` of transient SofaPython3 wrappers lost every leaf node; rules 3, 6, 7 all walked one-node chains for leaves. Fixed by keying on `getPathName()` (plus a leftover direct `id()` lookup in 7B). Regression test mirrors the reporter's tree shape and failed before the fix.
- Lesson recorded: a rule test that passes is not evidence the walk works; the reporter's own scene was the decisive check.

## M7 closed; Claude Code does not opt into MCP tasks (2026-09-03)

`runs_in_flight` entries now carry `as_task` / `task_key`, read from docket's `current_execution` contextvar (the FastMCP request context inside a worker is a restored snapshot and cannot answer the opt-in question). Calling `diagnose_scene` from Claude Code on the trunk scene logged `as_task: False`: Claude Code negotiates protocol 2026-07-28 but sends no tasks-extension capability, so the optional-mode tools run blocking for it. The FastMCP client path is verified as a real task. Also observed: Claude Code's stateless HTTP connection survives a server restart without `/mcp`, and its cached tool descriptions do not refresh on reconnect.

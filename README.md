# SOFA MCP

> An MCP server that lets LLM agents author, validate, debug, and render [SOFA](https://www.sofa-framework.org/) physics scenes from natural-language prompts.

For SOFA users who want an agent in the loop when building scenes, and for agent builders who want a real physics backend to drive.

![Three colored legs bending asymmetrically toward a common point](archiv/assets/tri_leg_cables_snapshot.png)

<!-- TODO: demo GIF from mcp_demo/*.webm -->

**Status:** research / portfolio project, no SLA. Tested against SOFA v24.12 with SofaPython3, SoftRobots, and SoftRobots.Inverse.

## What it produces

- **A scene file that initializes.** `validate_scene` runs it in a subprocess and fails on factory misses, removed constraints, missing meshes, and invalid linear systems, not just Python errors.
- **A health report.** `summarize_scene` checks nine scene rules (plugins, animation loop, solvers, constraints, mappings, topology, collision, units); `diagnose_scene` steps the scene and flags NaN, divergence, and QP infeasibility.
- **Pictures and numbers.** `render_scene_snapshot` renders the final frame headlessly; `run_and_extract` saves a field's per-step values to a file.

## Quick start

### Prerequisites

- SOFA Framework built with `SofaPython3`, `SoftRobots`, and `SoftRobots.Inverse`. `SOFA_ROOT` set to the install dir; `PYTHONPATH` includes `$SOFA_ROOT/plugins/SofaPython3/lib/python3/site-packages`.
- Python 3.10+ in a venv.

### Install

```bash
~/venv/bin/pip install .
```

Pulls `fastmcp`, `trimesh`, `gmsh`, `pymeshlab`, `scipy`, and `pyvista`. SOFA itself is not installed via pip — bring your own SOFA build (see Prerequisites).

### Run the server

```bash
~/venv/bin/python sofa_mcp/server.py
# or, after pip install:
sofa-mcp
```

The server listens on `http://127.0.0.1:8000/mcp` (streamable HTTP, JSON-RPC 2.0). With `--stdio` it serves over stdin/stdout instead, for a client that starts it (below). On every start it scans `$SOFA_ROOT/lib` in a subprocess to rebuild the plugin → component cache (`.sofa_mcp_results/.sofa-component-plugin-map.json`); this takes a few seconds.

### Connect your agent (Claude Code)

Without this step the tools are only reachable via raw `curl` — the agent loses the per-tool schemas and starts guessing tool names. Register the server once so the tools appear as native functions. Recommended: let Claude Code start the server itself over stdio, so there is no separate process to keep running:

```bash
claude mcp add --scope user sofa-mcp \
  -e SOFA_ROOT="$SOFA_ROOT" -e PYTHONPATH="$PYTHONPATH" \
  -- ~/venv/bin/python /absolute/path/to/SOFA_MCP/sofa_mcp/server.py --stdio
```

`SOFA_ROOT` and `PYTHONPATH` are captured from your shell when you run the command; the server refuses to start without them. Alternatively, run the HTTP server yourself (above) and register its URL:

```bash
claude mcp add --transport http --scope user sofa-mcp http://127.0.0.1:8000/mcp
```

- `--scope user` makes the tools available in **every** project on this machine — recommended, since scenes usually live in other repos.
- Drop the flag (local scope) to limit it to the current project, or use `--scope project` to write a shareable `.mcp.json` into the repo root.

Verify with `claude mcp list` (should show `sofa-mcp: ✓ connected`) or `/mcp` inside a session. Tools appear as `mcp__sofa-mcp__<tool_name>`.

With the HTTP registration, Claude Code does not start the server; start `sofa-mcp` before or during the session. Either way, if the server dies mid-session (`MCP error -32000: Connection closed`), restart it, run `/mcp` to reconnect, and check `~/.sofa_mcp_results/server.log`.

Other MCP clients (Gemini CLI, Cursor, Copilot CLI) connect the same way — point a `streamable-http` server entry at `http://127.0.0.1:8000/mcp` in the client's MCP config.

## Worked example: tri-leg cable robot

A natural-language prompt to the agent:

> I want a SOFA scene that has 3 vertical beams (as legs), fixed at one end, then each leg has 1 cable pulling so that it is actuated. The 3 cables have one common start point and end at the tip of the leg. Please help me implement the scene, validate, and output.

The agent goes through roughly these tool calls:

1. **`search_sofa_components`** to find solver / topology / forcefield components for FEM (`EulerImplicitSolver`, `SparseLDLSolver`, `RegularGridTopology`, `TetrahedronFEMForceField`).
2. **`get_plugins_for_components`** to resolve their required plugins in one batch.
3. The agent writes the `createScene(root)` body, gathering all `RequiredPlugin` calls at the top.
4. **`validate_scene`** confirms the scene initializes and animates one step.
5. **`write_and_test_scene`** re-validates and saves it to [`archiv/tri_leg_cables.py`](./archiv/tri_leg_cables.py).
6. **`render_scene_snapshot`** runs the simulation for 150 steps and renders the final state (the image at the top of this README).

The cables in the rendered scene contract by 22mm, 12mm, and 5mm — asymmetric values added by hand after the agent's initial draft, to make the deformation visually clear. Each leg's color comes from its `OglModel`; the renderer auto-discovers every `MechanicalObject` and pulls colors from sibling visual nodes.

## Second example: inverse control

[`archiv/tri_leg_inverse.py`](./archiv/tri_leg_inverse.py) turns the same robot into an inverse problem: each leg gets a `PositionEffector` goal, and `QPInverseProblemSolver` (SoftRobots.Inverse) finds the cable forces that move each tip to its goal. `test/test_observer/test_inverse_authoring.py` checks it runs 80 steps with no QP infeasibility or convergence stall.

## What's inside

| Category | Tools | Purpose |
|---|---|---|
| Scene authoring | `validate_scene`, `summarize_scene`, `write_and_test_scene`, `update_data_field` | Generate, validate, save, and patch SOFA scene files |
| Component lookup | `query_sofa_component`, `search_sofa_components`, `get_plugins_for_components` | Find components in the registry; resolve their plugins. `query_sofa_component` is template-aware and returns the registered template list + source header. |
| Mesh | `mesh_stats`, `find_indices_by_region`, `generate_volume_mesh` | Inspect meshes; convert STL surfaces to volumetric VTK via gmsh |
| Simulation | `run_and_extract`, `process_simulation_data`, `render_scene_snapshot` | Run scenes, extract data, render final-frame snapshots |
| Diagnostics | `diagnose_scene`, `enable_logs_and_run`, `perturb_and_run` | Smell-test a scene over N steps (NaN, divergence, QP infeasibility, ...); capture component logs; perturb a Data field and re-run to test a hypothesis |
| Misc | `server_status` | Server status, uptime, plugin-cache freshness, recent log lines |

17 tools total. Full schemas are exposed via MCP `tools/list`; per-tool documentation lives in [`skills/sofa-mcp/sofa-mcp/SKILL.md`](skills/sofa-mcp/sofa-mcp/SKILL.md).

## Architecture

```
LLM client (Claude / Gemini / Cursor / Copilot CLI)
     │
     ▼  MCP over HTTP :8000
┌─────────────────────────────────────────────┐
│  FastMCP server  (sofa_mcp/server.py)       │
│                                             │
│  architect/    scene authoring + validation │
│  observer/     stepping, rendering, extract │
│  optimizer/    AST-based scene patching     │
│  plugin cache  component → plugin lookup    │
└─────────────────────────────────────────────┘
     │
     ▼  subprocess / in-process
SOFA runtime  +  meshes/  +  generated scenes
```

Two execution boundaries to know about:

- **`scene_writer.py` and `mesh_generator.py`** spawn `~/venv/bin/python` subprocesses to run SOFA / gmsh — isolation by design.
- **`stepping.py` and `renderer.py`** load scenes in-process via `importlib`. Faster, but state can leak across calls.

## License

MIT, see [LICENSE](LICENSE).

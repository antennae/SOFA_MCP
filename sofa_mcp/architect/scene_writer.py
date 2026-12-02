import subprocess
import tempfile
import os
import pathlib
import json
import re
import uuid
from typing import Dict, Any, List, Optional, Tuple

_SUMMARY_RUNTIME_TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "_summary_runtime_template.py",
)

_VALIDATION_SUCCESS_SENTINEL = "SUCCESS: Scene initialized and animated 1 step."

# Init-time SOFA warnings that mean "the scene initialized but is structurally
# broken" — e.g. a constraint got silently removed, a linear system has null
# size, a mesh loader read nothing. We promote these to success=false so the
# agent doesn't mistake "subprocess returned 0" for "scene actually works".
_PROMOTED_WARNING_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("constraint_removed", re.compile(r"Constraint will be removed", re.IGNORECASE)),
    ("invalid_index", re.compile(r"Index\s+-?\d+\s+not valid", re.IGNORECASE)),
    ("invalid_linear_system", re.compile(r"Invalid Linear System to solve", re.IGNORECASE)),
    ("factory_miss", re.compile(r"cannot be found in the factory", re.IGNORECASE)),
    ("mesh_load_empty", re.compile(r"Loader did not find any (positions|vertices)", re.IGNORECASE)),
    ("mesh_file_missing", re.compile(r"(File not found|Cannot open file|does not exist)", re.IGNORECASE)),
)


def _scan_init_warnings(text: str) -> List[Dict[str, str]]:
    """Return one entry per promoted-warning hit in `text`.

    Each entry has a `pattern` slug (see `_PROMOTED_WARNING_PATTERNS`) and the
    matching log `line`. Callers use the presence of any entry as the signal to
    demote `success` to false."""
    if not text:
        return []
    hits: List[Dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        for slug, regex in _PROMOTED_WARNING_PATTERNS:
            if regex.search(line):
                hits.append({"pattern": slug, "line": line})
                break
    return hits


_SOFA_MSG_RE = re.compile(r"^\[(WARNING|ERROR)\]\s*(.*)$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
# Dedupe key: "[Class(instanceName)]" -> "[Class]", quoted names and paths
# -> '_', pointer addresses and digit runs -> "#", so the same message from
# many instances, nodes or indices collapses into one entry.
_SOFA_SOURCE_NAME_RE = re.compile(r"^\[([A-Za-z0-9_:<>, ]+)\([^)]*\)\]")
_QUOTED_RE = re.compile(r"'[^']*'")
_HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
_DIGITS_RE = re.compile(r"\d+")


def _collect_sofa_messages(text: str) -> List[Dict[str, Any]]:
    """Return SOFA's own [WARNING] / [ERROR] lines, deduplicated with counts.

    Each entry: {level, line, count}. `line` is the first occurrence verbatim;
    `count` is how many lines collapsed into it (same level and message once
    instance names, quoted names, addresses and digit runs are ignored).
    Order is first-seen."""
    if not text:
        return []
    entries: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for raw_line in text.splitlines():
        line = _ANSI_RE.sub("", raw_line).strip()
        m = _SOFA_MSG_RE.match(line)
        if not m:
            continue
        level, rest = m.group(1), m.group(2)
        key_text = _SOFA_SOURCE_NAME_RE.sub(r"[\1]", rest)
        key_text = _DIGITS_RE.sub("#", _HEX_RE.sub("#", _QUOTED_RE.sub("'_'", key_text)))
        key = (level, key_text)
        if key in entries:
            entries[key]["count"] += 1
        else:
            entries[key] = {"level": level, "line": line, "count": 1}
    return list(entries.values())


def _strip_success_sentinel(stdout: str) -> str:
    """Drop the validation-wrapper SUCCESS line from stdout before exposing
    it to the caller. Mirrors `summarize_scene`'s SCENE_SUMMARY_JSON pattern:
    the wrapper's success signal is the subprocess returncode, not a string
    in stdout, so the sentinel adds noise to the public field."""
    if not stdout or _VALIDATION_SUCCESS_SENTINEL not in stdout:
        return stdout
    kept = [line for line in stdout.splitlines() if _VALIDATION_SUCCESS_SENTINEL not in line]
    out = "\n".join(kept)
    if stdout.endswith("\n") and not out.endswith("\n"):
        out += "\n"
    return out


def _build_scene_source(script_content: str) -> str:
    """The user-provided script is now expected to be the full content,
    including the createScene(rootNode) function.
    """
    return script_content


def _build_wrapper_preamble(script_content: str, *, extra_imports: str = "") -> str:
    lines = [
        "import Sofa",
        "import Sofa.Core",
        "import Sofa.Simulation",
        "import sys",
    ]
    if extra_imports.strip():
        lines.append(extra_imports.strip())

    lines.append("")
    lines.append(script_content)
    lines.append("")
    return "\n".join(lines)


def _build_validation_wrapper(create_scene_function: str) -> str:
    preamble = _build_wrapper_preamble(create_scene_function)
    return (
        preamble
        + """
def validate():
    root = Sofa.Core.Node("root")
    try:
        if "createScene" not in globals():
            print("ERROR: createScene function missing", file=sys.stderr)
            sys.exit(1)

        createScene(root)
        Sofa.Simulation.init(root)
        Sofa.Simulation.animate(root, 0.01)
        print("SUCCESS: Scene initialized and animated 1 step.")
    except Exception as e:
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    validate()
"""
    )


def _load_plugin_map_for_wrapper() -> Dict[str, str]:
    """Load the plugin cache for embedding into the wrapper (so the subprocess
    doesn't have to load it itself)."""
    try:
        from . import plugin_cache  # type: ignore
    except Exception:
        return {}
    cache_path = plugin_cache.get_cache_path()
    if not os.path.exists(cache_path):
        return {}
    try:
        with open(cache_path, "r") as f:
            return json.load(f)
    except (IOError, json.JSONDecodeError):
        return {}


def _build_summary_wrapper(create_scene_function: str) -> str:
    """Assemble the summary subprocess script.

    Reads `_summary_runtime_template.py`, substitutes:
      - the embedded plugin map (replaces `PLUGIN_FOR_CLASS = {}`)
      - the user's createScene script (replaces the `# >>> USER_CREATE_SCENE <<<` marker)
    """
    template = pathlib.Path(_SUMMARY_RUNTIME_TEMPLATE_PATH).read_text(encoding="utf-8")

    plugin_map = _load_plugin_map_for_wrapper()
    plugin_literal = json.dumps(plugin_map, separators=(",", ":"))

    plugin_sentinel = "PLUGIN_FOR_CLASS = {}  # __SOFA_MCP_PLUGIN_MAP_SENTINEL__"
    user_sentinel = "# __SOFA_MCP_USER_CREATE_SCENE_SENTINEL__"
    if plugin_sentinel not in template:
        raise RuntimeError("Summary runtime template missing plugin-map sentinel.")
    if user_sentinel not in template:
        raise RuntimeError("Summary runtime template missing user-createScene sentinel.")

    out = template.replace(plugin_sentinel, f"PLUGIN_FOR_CLASS = {plugin_literal}", 1)
    out = out.replace(user_sentinel, create_scene_function, 1)
    return out


def validate_scene(
    script_content: str,
    *,
    timeout_s: int = 30,
    verbose: bool = False,
    output_filename: Optional[str] = None,
) -> Dict[str, Any]:
    """Validates a user-provided scene snippet by initializing and animating one step.

    The user-provided `script_content` must define `createScene(rootNode)`.
    Returns a dict with `success` plus stdout/stderr-derived error info.

    `verbose=False` (default) compacts the captured SOFA stdout/stderr
    via the shared allowlist + tail-anchor filter. `verbose=True` returns
    the full captured streams unchanged.

    If `output_filename` is provided, the validator subprocess runs with
    `cwd=<dir of output_filename>` so the scene's `__file__`-relative mesh
    paths resolve against the directory where the scene will eventually live.
    Without this, `__file__` evaluates to `/tmp/...` and loaders silently
    read empty meshes.
    """
    from sofa_mcp._log_compact import compact_log

    python_path = os.path.expanduser("~/venv/bin/python")
    create_scene_function = _build_scene_source(script_content)
    validation_wrapper = _build_validation_wrapper(create_scene_function)

    cwd: Optional[str] = None
    tmp_path: str
    if output_filename:
        out_dir = pathlib.Path(output_filename).expanduser().absolute().parent
        out_dir.mkdir(parents=True, exist_ok=True)
        cwd = str(out_dir)
        # Put the temp script next to the eventual scene file so that
        # __file__-relative paths resolve identically to a future `runSofa`.
        tmp_path = str(out_dir / f".sofa_mcp_validate_{uuid.uuid4().hex[:8]}.py")
        with open(tmp_path, "w", encoding="utf-8") as tmp:
            tmp.write(validation_wrapper)
    else:
        with tempfile.NamedTemporaryFile(suffix=".py", mode="w", encoding="utf-8", delete=False) as tmp:
            tmp.write(validation_wrapper)
            tmp_path = tmp.name

    try:
        result = subprocess.run(
            [python_path, tmp_path],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            cwd=cwd,
        )

        stdout_raw = result.stdout or ""
        stderr_raw = result.stderr or ""
        # Scan both streams — SOFA's [WARNING] lines can arrive on either,
        # depending on build / log routing.
        init_warnings = _scan_init_warnings(stdout_raw + "\n" + stderr_raw)
        sofa_messages = _collect_sofa_messages(stdout_raw + "\n" + stderr_raw)

        if result.returncode == 0:
            stdout = _strip_success_sentinel(stdout_raw)
            promoted = bool(init_warnings)
            n_err = sum(1 for m in sofa_messages if m["level"] == "ERROR")
            n_warn = len(sofa_messages) - n_err
            if promoted:
                message = (
                    "Scene initialized but a structural warning was promoted to failure. "
                    "See `init_warnings` for the matched lines."
                )
            elif n_err:
                # Any SOFA [ERROR] fails validation; warnings alone do not,
                # because working scenes print some (e.g. "Required data ...
                # has not been set. Falling back to default").
                message = (
                    f"Scene initialized and stepped, but SOFA printed {n_err} distinct error(s) "
                    f"and {n_warn} distinct warning(s). See `sofa_messages`."
                )
            elif sofa_messages:
                message = (
                    f"Scene initialized and stepped, but SOFA printed {n_warn} distinct "
                    f"warning(s). Read `sofa_messages` before trusting the scene."
                )
            else:
                message = "Scene validated."
            response: Dict[str, Any] = {
                "success": not promoted and not n_err,
                "message": message,
                "sofa_messages": sofa_messages,
                "stdout": stdout,
            }
            if init_warnings:
                response["init_warnings"] = init_warnings
            if not verbose:
                compacted, dropped = compact_log(stdout)
                response["stdout"] = compacted
                if dropped:
                    response["log_lines_dropped"] = dropped
            return response

        error_field = stderr_raw or stdout_raw
        stdout_field = stdout_raw
        response = {
            "success": False,
            "message": "Validation failed. Please correct the script based on the error.",
            "error": error_field,
            "sofa_messages": sofa_messages,
            "stdout": stdout_field,
        }
        if init_warnings:
            response["init_warnings"] = init_warnings
        if not verbose:
            error_compacted, error_dropped = compact_log(error_field)
            stdout_compacted, stdout_dropped = compact_log(stdout_field)
            response["error"] = error_compacted
            response["stdout"] = stdout_compacted
            total_dropped = error_dropped + stdout_dropped
            if total_dropped:
                response["log_lines_dropped"] = total_dropped
        return response

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": "Timeout",
            "message": "The scene took too long to initialize (possible infinite loop or massive mesh).",
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "An unexpected error occurred during execution.",
        }
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def summarize_scene(
    script_content: str, *, timeout_s: int = 30, verbose: bool = False,
    env: Dict[str, Any] = None, scene_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds the scene graph and returns a structured summary + basic rule checks.

    This does not call Sofa.Simulation.init/animate; it's intended for fast inspection
    and verification of scene structure.

    `verbose=False` (default) compacts the failure-path `error` field via
    the shared allowlist + tail-anchor filter. The success path returns
    only the parsed `SCENE_SUMMARY_JSON:` payload, so stdout never reaches
    the caller and `verbose` has no effect.

    `env`, when given, is merged over the current environment for the scene
    subprocess (not replacing it — SOFA_ROOT/PYTHONPATH must survive). Lets a
    caller summarize a scene variant selected by an env var.

    `scene_dir`, when given, is the directory of the scene file the content
    came from: the temp wrapper is written there and run with it as cwd, so
    sibling imports (`import common`) and `__file__`-relative paths resolve
    as they do under `runSofa`.
    """
    from sofa_mcp._log_compact import compact_log

    python_path = os.path.expanduser("~/venv/bin/python")
    subprocess_env = (
        {**os.environ, **{str(k): str(v) for k, v in env.items()}} if env else None
    )
    create_scene_function = _build_scene_source(script_content)
    summary_wrapper = _build_summary_wrapper(create_scene_function)

    cwd: Optional[str] = None
    if scene_dir:
        cwd = str(pathlib.Path(scene_dir).expanduser().absolute())
        tmp_path = os.path.join(cwd, f".sofa_mcp_summarize_{uuid.uuid4().hex[:8]}.py")
        with open(tmp_path, "w", encoding="utf-8") as tmp:
            tmp.write(summary_wrapper)
    else:
        with tempfile.NamedTemporaryFile(suffix=".py", mode="w", encoding="utf-8", delete=False) as tmp:
            tmp.write(summary_wrapper)
            tmp_path = tmp.name

    def _failure(message: str, error: str) -> Dict[str, Any]:
        response: Dict[str, Any] = {"success": False, "message": message, "error": error}
        if not verbose:
            compacted, dropped = compact_log(error or "")
            response["error"] = compacted
            if dropped:
                response["log_lines_dropped"] = dropped
        return response

    try:
        result = subprocess.run(
            [python_path, tmp_path],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=subprocess_env,
            cwd=cwd,
        )

        summary_line = None
        for line in (result.stdout or "").splitlines()[::-1]:
            if line.startswith("SCENE_SUMMARY_JSON:"):
                summary_line = line
                break

        # Check for the payload before the returncode: SofaPython3 can segfault
        # at interpreter teardown after the summary was already printed, and
        # that run is a success, not a failure.
        if not summary_line:
            if result.returncode != 0:
                return _failure("Scene summary failed.", result.stderr or result.stdout or "")
            return _failure("Scene summary did not produce JSON output.", result.stdout or "")

        import json

        payload = summary_line[len("SCENE_SUMMARY_JSON:") :]
        parsed = json.loads(payload)
        if result.returncode != 0:
            parsed["teardown_returncode"] = result.returncode
        return parsed

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": "Timeout",
            "message": "The scene took too long to build (possible infinite loop or massive mesh).",
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "message": "An unexpected error occurred during summarization.",
        }
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def write_scene(script_content: str, output_filename: str) -> Dict[str, Any]:
    """Writes the generated SOFA scene (utilities + user content + createScene) to disk.

    This does not run validation. Prefer calling `validate_scene` first.
    """

    create_scene_function = _build_scene_source(script_content)
    output_path = pathlib.Path(output_filename).absolute()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(create_scene_function)

    return {
        "success": True,
        "message": "Scene saved.",
        "path": str(output_path),
    }


def write_and_test_scene(script_content: str, output_filename: str) -> Dict[str, Any]:
    """Validates a scene snippet and writes it to disk only on success.

    Validation runs with the subprocess `cwd` set to the eventual on-disk
    directory of `output_filename`, so `__file__`-relative mesh paths resolve
    consistently between validation and a later `runSofa` invocation.
    """

    validation = validate_scene(script_content, output_filename=output_filename)
    if not validation.get("success"):
        failure: Dict[str, Any] = {
            "success": False,
            "error": validation.get("error"),
            "message": validation.get("message", "Validation failed."),
            "sofa_messages": validation.get("sofa_messages", []),
            "stdout": validation.get("stdout", ""),
        }
        if validation.get("init_warnings"):
            failure["init_warnings"] = validation["init_warnings"]
        return failure

    written = write_scene(script_content, output_filename)
    sofa_messages = validation.get("sofa_messages", [])
    result: Dict[str, Any] = {
        "success": True,
        "message": (
            "Scene saved. " + validation["message"] if sofa_messages
            else "Scene validated and saved."
        ),
        "path": written.get("path"),
        "sofa_messages": sofa_messages,
        "stdout": validation.get("stdout", ""),
    }
    if validation.get("init_warnings"):
        result["init_warnings"] = validation["init_warnings"]
    return result


def load_scene(scene_path: str, *, max_bytes: int = 1_000_000) -> Dict[str, Any]:
    """Loads a scene file from disk and returns its contents.

    Intended for agentic workflows that need to *edit an existing* scene rather than
    generating from scratch.
    """

    path = pathlib.Path(scene_path).expanduser()
    try:
        path = path.resolve()
    except Exception:
        path = path.absolute()

    if not path.exists():
        return {
            "success": False,
            "message": "Scene file not found.",
            "error": f"Path does not exist: {path}",
            "path": str(path),
        }

    if not path.is_file():
        return {
            "success": False,
            "message": "Scene path is not a file.",
            "error": f"Not a file: {path}",
            "path": str(path),
        }

    size_bytes = path.stat().st_size
    if size_bytes > max_bytes:
        return {
            "success": False,
            "message": "Scene file is too large to load.",
            "error": f"File size {size_bytes} exceeds max_bytes={max_bytes}",
            "path": str(path),
            "size_bytes": size_bytes,
        }

    content = path.read_text(encoding="utf-8", errors="replace")
    return {
        "success": True,
        "message": "Scene loaded.",
        "path": str(path),
        "size_bytes": size_bytes,
        "content": content,
    }


def _find_nth(haystack: str, needle: str, n: int) -> int:
    if n < 1:
        raise ValueError("occurrence must be >= 1")
    start = 0
    for _ in range(n):
        idx = haystack.find(needle, start)
        if idx == -1:
            return -1
        start = idx + len(needle)
    return idx


def patch_scene(scene_path: str, patch: Any) -> Dict[str, Any]:
    """Applies a structured text patch to an existing scene file.

    Patch format (single op dict):
      - {"op": "replace", "old": str, "new": str, "count"?: int}
      - {"op": "insert_before"|"insert_after", "anchor": str, "text": str, "occurrence"?: int}
      - {"op": "append"|"prepend", "text": str}

    You can also pass a list of such operations to apply them sequentially.
    """

    loaded = load_scene(scene_path)
    if not loaded.get("success"):
        return loaded

    original = loaded.get("content", "")
    updated = original

    ops = patch if isinstance(patch, list) else [patch]
    if not isinstance(ops, list) or len(ops) == 0:
        return {
            "success": False,
            "message": "Invalid patch format.",
            "error": "patch must be a dict or a non-empty list of dicts",
            "path": loaded.get("path"),
        }

    applied_ops = 0
    for op in ops:
        if not isinstance(op, dict):
            return {
                "success": False,
                "message": "Invalid patch operation.",
                "error": "Each patch operation must be an object/dict",
                "path": loaded.get("path"),
            }

        op_name = op.get("op") or op.get("type")
        if not isinstance(op_name, str) or not op_name:
            return {
                "success": False,
                "message": "Invalid patch operation.",
                "error": "Missing patch field 'op'",
                "path": loaded.get("path"),
            }

        if op_name == "replace":
            old = op.get("old")
            new = op.get("new")
            if not isinstance(old, str) or not isinstance(new, str):
                return {
                    "success": False,
                    "message": "Invalid replace operation.",
                    "error": "replace op requires string fields 'old' and 'new'",
                    "path": loaded.get("path"),
                }

            count = op.get("count", 1)
            if not isinstance(count, int) or count < 1:
                return {
                    "success": False,
                    "message": "Invalid replace operation.",
                    "error": "replace op 'count' must be an int >= 1",
                    "path": loaded.get("path"),
                }

            if old not in updated:
                return {
                    "success": False,
                    "message": "Patch could not be applied.",
                    "error": "replace target not found",
                    "path": loaded.get("path"),
                }

            updated = updated.replace(old, new, count)
            applied_ops += 1

        elif op_name in ("insert_before", "insert_after"):
            anchor = op.get("anchor")
            text = op.get("text")
            if not isinstance(anchor, str) or not isinstance(text, str):
                return {
                    "success": False,
                    "message": "Invalid insert operation.",
                    "error": "insert op requires string fields 'anchor' and 'text'",
                    "path": loaded.get("path"),
                }

            occurrence = op.get("occurrence", 1)
            if not isinstance(occurrence, int) or occurrence < 1:
                return {
                    "success": False,
                    "message": "Invalid insert operation.",
                    "error": "insert op 'occurrence' must be an int >= 1",
                    "path": loaded.get("path"),
                }

            idx = _find_nth(updated, anchor, occurrence)
            if idx == -1:
                return {
                    "success": False,
                    "message": "Patch could not be applied.",
                    "error": "insert anchor not found",
                    "path": loaded.get("path"),
                }

            insert_at = idx if op_name == "insert_before" else (idx + len(anchor))
            updated = updated[:insert_at] + text + updated[insert_at:]
            applied_ops += 1

        elif op_name in ("append", "prepend"):
            text = op.get("text")
            if not isinstance(text, str):
                return {
                    "success": False,
                    "message": "Invalid append/prepend operation.",
                    "error": "append/prepend op requires string field 'text'",
                    "path": loaded.get("path"),
                }

            updated = (text + updated) if op_name == "prepend" else (updated + text)
            applied_ops += 1

        else:
            return {
                "success": False,
                "message": "Unsupported patch operation.",
                "error": f"Unsupported op: {op_name}",
                "path": loaded.get("path"),
            }

    if updated == original:
        return {
            "success": False,
            "message": "No changes applied.",
            "error": "Patch operations resulted in no modifications",
            "path": loaded.get("path"),
        }

    path = pathlib.Path(loaded["path"])
    path.write_text(updated, encoding="utf-8")
    return {
        "success": True,
        "message": "Scene patched.",
        "path": str(path),
        "applied_ops": applied_ops,
        "size_bytes": path.stat().st_size,
    }

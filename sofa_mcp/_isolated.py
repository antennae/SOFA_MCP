"""Run a SOFA-touching function in a fresh `~/venv/bin/python` subprocess.

The server process never imports SOFA: SOFA writes to stdout (banner on
import, [INFO] lines on plugin load and teardown), which would corrupt a stdio
JSON-RPC stream, and some components kill or hang the process that
instantiates them. Every tool that needs SOFA goes through `call_isolated`.

The child is `_isolated_runner.py`. Arguments go in and the result comes back
as JSON files, so whatever the child prints never reaches the caller.
"""

import json
import os
import subprocess
import tempfile
from typing import Any, Dict, Optional

PYTHON = os.path.expanduser("~/venv/bin/python")
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_isolated_runner.py")


def call_isolated(
    module: str,
    function: str,
    kwargs: Dict[str, Any],
    *,
    timeout_s: Optional[float] = None,
) -> Any:
    """Return `module.function(**kwargs)` computed in a subprocess.

    The return value must be JSON-serializable (non-JSON values are passed
    through `str`). If the child times out, crashes or writes no result, the
    return is `{"success": False, "error": ..., "output_tail": ...}`;
    `output_tail` holds the last 20 lines the child printed."""
    with tempfile.NamedTemporaryFile(suffix=".json", mode="w", delete=False, encoding="utf-8") as f:
        json.dump(kwargs, f)
        args_path = f.name
    out_path = args_path[:-5] + ".out.json"
    try:
        try:
            proc = subprocess.run(
                [PYTHON, RUNNER, module, function, args_path, out_path],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {
                "success": False,
                "error": f"Timeout: {function} did not return within {timeout_s}s.",
            }
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            tail = "\n".join(((proc.stderr or "") + (proc.stdout or "")).splitlines()[-20:])
            how = (f"was killed by signal {-proc.returncode}" if proc.returncode < 0
                   else f"exited with code {proc.returncode}")
            return {
                "success": False,
                "error": f"The {function} subprocess {how}; no result.",
                "output_tail": tail,
            }
    finally:
        for p in (args_path, out_path):
            try:
                os.remove(p)
            except OSError:
                pass

"""Subprocess entry for `sofa_mcp._isolated.call_isolated`.

Argv: <module> <function> <args_json_path> <output_json_path>. Calls
`module.function(**args)` and writes the return value as JSON. Anything the
call prints stays in this process's stdout/stderr; only the output file is read.
"""

import importlib
import json
import os
import sys

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


def main():
    module_name, function_name, args_path, out_path = sys.argv[1:5]
    with open(args_path, "r", encoding="utf-8") as f:
        kwargs = json.load(f)
    fn = getattr(importlib.import_module(module_name), function_name)
    result = fn(**kwargs)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, default=str)


if __name__ == "__main__":
    main()

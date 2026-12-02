"""Subprocess entry for `component_query.query_sofa_component_isolated`.

Argv: <args_json_path> <output_json_path>. Writes the query result as JSON.
SOFA prints to stdout/stderr freely here; only the output file is read.
"""

import json
import os
import sys

_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)


def main():
    args_path, out_path = sys.argv[1], sys.argv[2]
    with open(args_path, "r", encoding="utf-8") as f:
        args = json.load(f)
    from sofa_mcp.architect.component_query import query_sofa_component
    result = query_sofa_component(**args)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, default=str)


if __name__ == "__main__":
    main()

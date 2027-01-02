from __future__ import annotations

import json
import pathlib
import sys


def main() -> int:
    cov_path = pathlib.Path("coverage.json")
    data = json.loads(cov_path.read_text(encoding="utf-8"))
    files = data.get("files", {})
    if not files:
        sys.stderr.write("No files found in coverage.json\n")
        return 1

    failed = False
    for fpath, info in sorted(files.items()):
        norm = fpath.replace("\\", "/")
        if "pytest_ctrf_report/" not in norm:
            continue
        s = info["summary"]
        num_stmts = int(s["num_statements"])
        covered_lines = int(s["covered_lines"])
        num_branches = int(s.get("num_branches", 0))
        covered_branches = int(s.get("covered_branches", 0))
        line_pct = 100.0 if num_stmts == 0 else (100.0 * covered_lines / num_stmts)
        branch_pct = 100.0 if num_branches == 0 else (100.0 * covered_branches / num_branches)
        print(f"{norm}: lines={line_pct:.2f}% ({covered_lines}/{num_stmts}), branches={branch_pct:.2f}% ({covered_branches}/{num_branches})")
        if line_pct < 85.0 or branch_pct < 75.0:
            sys.stderr.write(
                f"FAIL per-file coverage floor on {norm}: line={line_pct:.2f}% (min 85%), branch={branch_pct:.2f}% (min 75%)\n"
            )
            failed = True

    cov_path.unlink(missing_ok=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

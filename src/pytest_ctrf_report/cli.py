from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any

from . import __version__
from .ctrf import merge_ctrf_reports, validate_ctrf_report
from .sarif import ctrf_to_sarif


def _emit_cli_error(msg: str, *, wants_json: bool) -> int:
    if wants_json:
        sys.stdout.write(
            json.dumps(
                {"ok": False, "valid": False, "error": msg, "errors": [msg], "code": 2},
                ensure_ascii=False,
            )
            + "\n"
        )
    else:
        sys.stderr.write(f"ERROR: {msg}\n")
    return 2


def _load_json_object(path_str: str) -> dict[str, Any]:
    data = json.loads(pathlib.Path(path_str).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Root CTRF payload in {path_str!r} must be a JSON object.")
    return data


def run_cli(argv: list[str] | None = None) -> int:
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    wants_json = "--json" in effective_argv

    if "--version" in effective_argv or "-V" in effective_argv:
        sys.stdout.write(f"{__version__}\n")
        return 0

    parser = argparse.ArgumentParser(
        prog="pytest-ctrf-report",
        description="Merge, validate, and convert CTRF v0.0.4 test reports.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_merge = sub.add_parser("merge", help="Merge multiple sharded CTRF JSON reports")
    p_merge.add_argument("inputs", nargs="+", help="Input CTRF JSON files")
    p_merge.add_argument("-o", "--output", default="-", help="Output file path ('-' for stdout)")
    p_merge.add_argument("--deduplicate", action="store_true", help="Keep only the latest entry per test name")
    p_merge.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON status to stdout when writing to file")

    p_val = sub.add_parser("validate", help="Validate a CTRF v0.0.4 JSON report")
    p_val.add_argument("input", help="Input CTRF JSON file")
    p_val.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable validation JSON")

    p_sarif = sub.add_parser("to-sarif", help="Convert a CTRF JSON report to OASIS SARIF 2.1.0")
    p_sarif.add_argument("input", help="Input CTRF JSON file")
    p_sarif.add_argument("-o", "--output", default="-", help="Output SARIF file ('-' for stdout)")
    p_sarif.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON status to stdout when writing to file")

    try:
        args = parser.parse_args(effective_argv)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else 2
        if code == 0:
            return 0
        return _emit_cli_error("Invalid CLI arguments.", wants_json=wants_json) if wants_json else 2

    try:
        if args.cmd == "merge":
            if args.output == "-" and args.as_json:
                raise ValueError("merge --json requires -o <output.json> so stdout is not mixed with raw CTRF JSON.")
            reports = [_load_json_object(p) for p in args.inputs]
            merged = merge_ctrf_reports(reports, deduplicate=bool(args.deduplicate))
            text = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
            if args.output == "-":
                sys.stdout.write(text)
            else:
                out = pathlib.Path(args.output)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8")
                if args.as_json:
                    sys.stdout.write(
                        json.dumps(
                            {"ok": True, "output": str(out), "tests": merged["results"]["summary"]["tests"]},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            return 0

        if args.cmd == "validate":
            raw_data = json.loads(pathlib.Path(args.input).read_text(encoding="utf-8"))
            errs = validate_ctrf_report(raw_data)
            if args.as_json:
                sys.stdout.write(
                    json.dumps({"valid": len(errs) == 0, "errors": errs}, ensure_ascii=False) + "\n"
                )
                return 0 if not errs else 1
            if errs:
                for e in errs:
                    sys.stderr.write(f"ERROR: {e}\n")
                return 1
            return 0

        if args.cmd == "to-sarif":
            if args.output == "-" and args.as_json:
                raise ValueError("to-sarif --json requires -o <output.sarif> so stdout is not mixed with raw SARIF JSON.")
            data = _load_json_object(args.input)
            sarif = ctrf_to_sarif(data)
            text = json.dumps(sarif, indent=2, ensure_ascii=False) + "\n"
            if args.output == "-":
                sys.stdout.write(text)
            else:
                out = pathlib.Path(args.output)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8")
                if args.as_json:
                    sys.stdout.write(
                        json.dumps(
                            {"ok": True, "output": str(out), "results": len(sarif["runs"][0]["results"])},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            return 0
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
        return _emit_cli_error(str(exc), wants_json=bool(getattr(args, "as_json", False) or wants_json))

    return _emit_cli_error("Unknown command.", wants_json=wants_json)  # pragma: no cover


def main() -> None:
    raise SystemExit(run_cli())

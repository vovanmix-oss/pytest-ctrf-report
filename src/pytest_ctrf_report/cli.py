from __future__ import annotations

import argparse
import json
import pathlib
import sys

from .ctrf import merge_ctrf_reports, validate_ctrf_report
from .sarif import ctrf_to_sarif


def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pytest-ctrf-report",
        description="Merge, validate, and convert CTRF v0.0.4 test reports.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_merge = sub.add_parser("merge", help="Merge multiple sharded CTRF JSON reports")
    p_merge.add_argument("inputs", nargs="+", help="Input CTRF JSON files")
    p_merge.add_argument("-o", "--output", default="-", help="Output file path ('-' for stdout)")

    p_val = sub.add_parser("validate", help="Validate a CTRF v0.0.4 JSON report")
    p_val.add_argument("input", help="Input CTRF JSON file")

    p_sarif = sub.add_parser("to-sarif", help="Convert a CTRF JSON report to OASIS SARIF 2.1.0")
    p_sarif.add_argument("input", help="Input CTRF JSON file")
    p_sarif.add_argument("-o", "--output", default="-", help="Output SARIF file ('-' for stdout)")

    args = parser.parse_args(argv)

    if args.cmd == "merge":
        reports = [json.loads(pathlib.Path(p).read_text(encoding="utf-8")) for p in args.inputs]
        merged = merge_ctrf_reports(reports)
        text = json.dumps(merged, indent=2) + "\n"
        if args.output == "-":
            sys.stdout.write(text)
        else:
            out = pathlib.Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
        return 0

    if args.cmd == "validate":
        data = json.loads(pathlib.Path(args.input).read_text(encoding="utf-8"))
        errs = validate_ctrf_report(data)
        if errs:
            for e in errs:
                sys.stderr.write(f"ERROR: {e}\n")
            return 1
        return 0

    if args.cmd == "to-sarif":
        data = json.loads(pathlib.Path(args.input).read_text(encoding="utf-8"))
        sarif = ctrf_to_sarif(data)
        text = json.dumps(sarif, indent=2) + "\n"
        if args.output == "-":
            sys.stdout.write(text)
        else:
            out = pathlib.Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
        return 0

    return 1


def main() -> None:
    raise SystemExit(run_cli())

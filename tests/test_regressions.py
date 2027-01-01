import json
import pathlib
from pytest_ctrf_report.ctrf import merge_ctrf_reports, validate_ctrf_report
from pytest_ctrf_report.sarif import ctrf_to_sarif
from pytest_ctrf_report.cli import run_cli


def test_validate_rejects_bool_and_negative_summary_counts() -> None:
    bad_bool = {
        "reportFormat": "CTRF",
        "specVersion": "0.0.4",
        "results": {
            "tool": {"name": "pytest"},
            "summary": {
                "tests": True,
                "passed": 1,
                "failed": 0,
                "skipped": 0,
                "pending": 0,
                "other": 0,
                "start": 1000,
                "stop": 2000,
            },
            "tests": [],
        },
    }
    errs = validate_ctrf_report(bad_bool)
    assert any("summary.tests" in e for e in errs)

    bad_neg = {
        "reportFormat": "CTRF",
        "specVersion": "0.0.4",
        "results": {
            "tool": {"name": "pytest"},
            "summary": {
                "tests": -1,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "pending": 0,
                "other": 0,
                "start": 1000,
                "stop": 2000,
            },
            "tests": [],
        },
    }
    errs2 = validate_ctrf_report(bad_neg)
    assert any("summary.tests" in e for e in errs2)


def test_merge_ignores_bool_timestamps_and_sarif_handles_malformed_line() -> None:
    shard = {
        "reportFormat": "CTRF",
        "specVersion": "0.0.4",
        "results": {
            "tool": {"name": "pytest"},
            "summary": {"tests": 1, "passed": 0, "failed": 1, "skipped": 0, "pending": 0, "other": 0, "start": True, "stop": False},
            "tests": [{"name": "test_x", "status": "failed", "duration": 5, "filePath": "t.py", "line": "not-a-line"}],
        },
    }
    merged = merge_ctrf_reports([shard])
    assert merged["results"]["summary"]["start"] == 0
    assert merged["results"]["summary"]["stop"] == 0

    sarif = ctrf_to_sarif(shard)
    region = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]
    assert region["startLine"] == 1


def test_cli_validate_json_and_exit_code_2(tmp_path: pathlib.Path, capsys) -> None:
    assert run_cli(["validate", str(tmp_path / "missing.json"), "--json"]) == 2
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    assert run_cli(["validate", str(bad_json)]) == 2

    valid = tmp_path / "valid.json"
    valid.write_text(
        json.dumps(
            {
                "reportFormat": "CTRF",
                "specVersion": "0.0.4",
                "results": {
                    "tool": {"name": "pytest"},
                    "summary": {"tests": 0, "passed": 0, "failed": 0, "skipped": 0, "pending": 0, "other": 0, "start": 0, "stop": 0},
                    "tests": [],
                },
            }
        ),
        encoding="utf-8",
    )
    capsys.readouterr()
    assert run_cli(["validate", str(valid), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"valid": True, "errors": []}

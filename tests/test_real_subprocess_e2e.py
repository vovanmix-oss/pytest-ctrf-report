import json
import os
import pathlib
import subprocess
import sys
from pytest_ctrf_report.ctrf import validate_ctrf_report


def test_real_pytest_subprocess_emits_valid_ctrf_v1_json_sarif_and_step_summary(tmp_path: pathlib.Path) -> None:
    sample_suite = tmp_path / "test_sample_suite.py"
    sample_suite.write_text(
        "import pytest\n"
        "def test_ok(): assert 1 + 1 == 2\n"
        "@pytest.mark.parametrize('x', ['a::b', 'c[1]'])\n"
        "def test_param(x): assert len(x) > 0\n"
        "@pytest.mark.skip(reason='maintenance')\n"
        "def test_skip(): pass\n"
        "def test_fail(): assert {'k': 1} == {'k': 2}\n",
        encoding="utf-8",
    )
    ctrf_out = tmp_path / "ctrf.json"
    sarif_out = tmp_path / "failures.sarif"
    v1_out = tmp_path / "report-v1.json"
    summary_md = tmp_path / "step_summary.md"

    src_dir = str(pathlib.Path(__file__).resolve().parents[1] / "src")
    env = {
        **os.environ,
        "PYTHONPATH": src_dir + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else ""),
        "GITHUB_STEP_SUMMARY": str(summary_md),
    }
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(sample_suite),
            f"--ctrf-report={ctrf_out}",
            f"--sarif-report={sarif_out}",
            "--ctrf-github-summary",
            "--json-report",
            f"--json-report-file={v1_out}",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1  # test_fail exited 1

    ctrf = json.loads(ctrf_out.read_text(encoding="utf-8"))
    assert validate_ctrf_report(ctrf) == []
    assert ctrf["results"]["summary"]["tests"] == 5
    assert ctrf["results"]["summary"]["passed"] == 3
    assert ctrf["results"]["summary"]["skipped"] == 1
    assert ctrf["results"]["summary"]["failed"] == 1

    sarif = json.loads(sarif_out.read_text(encoding="utf-8"))
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"][0]["results"]) == 1
    assert sarif["runs"][0]["results"][0]["ruleId"] == "pytest/test-failure"
    assert "test_fail" in json.dumps(sarif["runs"][0]["results"][0])

    v1 = json.loads(v1_out.read_text(encoding="utf-8"))
    assert v1["summary"]["total"] == 5
    assert v1["summary"]["failed"] == 1
    assert summary_md.exists() and "| 5 | 3 | 1 | 1 |" in summary_md.read_text(encoding="utf-8")

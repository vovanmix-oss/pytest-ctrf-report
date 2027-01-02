from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

from pytest_ctrf_report import (
    build_ctrf_report,
    ctrf_to_sarif,
    merge_ctrf_reports,
    validate_ctrf_report,
)
from pytest_ctrf_report.cli import run_cli


def main() -> int:
    passed = 0

    def check(name: str, fn: object) -> None:
        nonlocal passed
        assert callable(fn)
        fn()
        passed += 1

    # 1-12: Real pytest subprocess wild suite covering setup/call/teardown/xfail/skip/parametrize/collection
    with tempfile.TemporaryDirectory(prefix="ctrf-wild-") as tmp_str:
        tmp = pathlib.Path(tmp_str)
        suite_file = tmp / "test_wild_matrix.py"
        suite_file.write_text(
            """
import pytest

@pytest.fixture
def teardown_skip():
    yield
    pytest.skip("skip during teardown")

@pytest.fixture
def teardown_err():
    yield
    raise RuntimeError("teardown crash")

@pytest.fixture
def setup_err():
    raise ValueError("setup crash")

def test_01_pass(): assert True
def test_02_fail(): assert 1 == 2, "plain fail"
def test_03_setup_err(setup_err): assert True
def test_04_call_pass_teardown_err(teardown_err): assert True
def test_05_call_fail_teardown_err(teardown_err): assert False, "call crash"
def test_06_call_fail_teardown_skip(teardown_skip): assert False, "must stay failed"

@pytest.mark.xfail(strict=False, reason="expected")
def test_07_xfail_expected(): assert False

@pytest.mark.xfail(strict=False, reason="unexpected pass")
def test_08_xpass_nonstrict(): assert True

@pytest.mark.xfail(strict=True, reason="strict unexpected pass")
def test_09_xpass_strict(): assert True

@pytest.mark.skip(reason="decorator skip")
def test_10_decorator_skip(): pass

def test_11_inline_skip(): pytest.skip("runtime skip")

@pytest.mark.parametrize("ident", ["a::b::c", "pkg[0]::item", "café_🚀", "pipe|html<script>"])
def test_12_parametrized_wild_ids(ident):
    assert len(ident) > 0
""",
            encoding="utf-8",
        )

        ctrf_out = tmp / "deep" / "nested" / "ctrf.json"
        sarif_out = tmp / "deep" / "nested" / "out.sarif"
        v1_out = tmp / "deep" / "nested" / "v1.json"
        gh_sum = tmp / "gh_summary.md"

        env = {**os.environ, "GITHUB_STEP_SUMMARY": str(gh_sum)}
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                str(suite_file),
                f"--ctrf-report={ctrf_out}",
                f"--sarif-report={sarif_out}",
                "--json-report",
                f"--json-report-file={v1_out}",
            ],
            cwd=str(tmp),
            env=env,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 1

        ctrf = json.loads(ctrf_out.read_text(encoding="utf-8"))
        by_short = {t["name"].split("::", 1)[-1]: t for t in ctrf["results"]["tests"]}

        check("wild-01-ctrf-schema-valid", lambda: _assert_eq(validate_ctrf_report(ctrf), []))
        check("wild-02-plain-pass", lambda: _assert_eq(by_short["test_01_pass"]["status"], "passed"))
        check("wild-03-plain-fail", lambda: _assert_eq(by_short["test_02_fail"]["status"], "failed"))
        check("wild-04-setup-error", lambda: _assert_in("setup crash", by_short["test_03_setup_err"].get("trace", "")))
        check("wild-05-teardown-error-trace", lambda: _assert_in("teardown crash", by_short["test_04_call_pass_teardown_err"].get("trace", "")))
        check("wild-06-dual-call-and-teardown-fail", lambda: _assert_in("call crash", by_short["test_05_call_fail_teardown_err"].get("trace", "")))
        check("wild-07-call-fail-teardown-skip-stays-failed", lambda: _assert_eq(by_short["test_06_call_fail_teardown_skip"]["status"], "failed"))
        check("wild-08-xfail-expected-is-skipped", lambda: _assert_eq(by_short["test_07_xfail_expected"]["status"], "skipped"))
        check("wild-09-xpass-nonstrict-is-passed", lambda: _assert_eq(by_short["test_08_xpass_nonstrict"]["status"], "passed"))
        check("wild-10-xpass-strict-is-failed", lambda: _assert_eq(by_short["test_09_xpass_strict"]["status"], "failed"))
        check("wild-11-decorator-and-inline-skips", lambda: _assert_eq((by_short["test_10_decorator_skip"]["status"], by_short["test_11_inline_skip"]["status"]), ("skipped", "skipped")))
        check("wild-12-parametrized-colons-unicode-brackets", lambda: _assert_eq(by_short["test_12_parametrized_wild_ids[a::b::c]"]["status"], "passed"))

        sarif = json.loads(sarif_out.read_text(encoding="utf-8"))
        check("wild-13-sarif-failure-count-matches-ctrf", lambda: _assert_eq(len(sarif["runs"][0]["results"]), ctrf["results"]["summary"]["failed"]))
        check("wild-14-github-step-summary-created", lambda: _assert_eq(gh_sum.exists(), True))

        # 15-16: Collection SyntaxError & module-level allow_module_level skip
        bad_file = tmp / "test_syntax_broken.py"
        bad_file.write_text("def test_oops(:\n    pass\n", encoding="utf-8")
        col_ctrf = tmp / "col_ctrf.json"
        col_sarif = tmp / "col_sarif.json"
        p_col = subprocess.run(
            [sys.executable, "-m", "pytest", str(bad_file), f"--ctrf-report={col_ctrf}", f"--sarif-report={col_sarif}"],
            cwd=str(tmp),
            capture_output=True,
            text=True,
        )
        check("wild-15-collection-syntax-error-exit-2", lambda: _assert_eq(p_col.returncode, 2))
        col_sarif_doc = json.loads(col_sarif.read_text(encoding="utf-8"))
        check("wild-16-collection-error-emitted-in-sarif", lambda: _assert_eq(col_sarif_doc["runs"][0]["results"][0]["ruleId"], "pytest/collection-error"))

        mod_skip = tmp / "test_mod_skip.py"
        mod_skip.write_text("import pytest\npytest.skip('skip whole module', allow_module_level=True)\n", encoding="utf-8")
        mod_ctrf = tmp / "mod_ctrf.json"
        p_mod = subprocess.run([sys.executable, "-m", "pytest", str(mod_skip), f"--ctrf-report={mod_ctrf}"], cwd=str(tmp), capture_output=True, text=True)
        check("wild-17-module-level-skip-valid-ctrf", lambda: _assert_eq((p_mod.returncode, validate_ctrf_report(json.loads(mod_ctrf.read_text(encoding="utf-8")))), (5, [])))

        # 18: stdout streaming `--ctrf-report=- -q`
        p_stream = subprocess.run(
            [sys.executable, "-m", "pytest", str(suite_file), "-k", "test_01_pass", "--ctrf-report=-", "-q"],
            cwd=str(tmp),
            capture_output=True,
            text=True,
        )
        idx_l = p_stream.stdout.find("{")
        idx_r = p_stream.stdout.rfind("}")
        check("wild-18-ctrf-stdout-streaming", lambda: _assert_eq(validate_ctrf_report(json.loads(p_stream.stdout[idx_l : idx_r + 1])), []))

        # 19-38: CTRF validator, merger, SARIF, and CLI adversarial corpus
        check("wild-19-reject-bool-tests-count", lambda: _assert_true(len(validate_ctrf_report(_mut_summary({"tests": True}))) > 0))
        check("wild-20-reject-bool-duration", lambda: _assert_true(len(validate_ctrf_report(_mut_test({"duration": True}))) > 0))
        check("wild-21-reject-nan-duration", lambda: _assert_true(len(validate_ctrf_report(_mut_test({"duration": float("nan")}))) > 0))
        check("wild-22-reject-inf-duration", lambda: _assert_true(len(validate_ctrf_report(_mut_test({"duration": float("inf")}))) > 0))
        check("wild-23-reject-neg-duration", lambda: _assert_true(len(validate_ctrf_report(_mut_test({"duration": -0.01}))) > 0))
        check("wild-24-reject-summary-sum-mismatch", lambda: _assert_true(len(validate_ctrf_report(_mut_summary({"tests": 5}))) > 0))
        check("wild-25-reject-stop-before-start", lambda: _assert_true(len(validate_ctrf_report(_mut_summary({"start": 500, "stop": 100}))) > 0))
        check("wild-26-reject-unknown-status", lambda: _assert_true(len(validate_ctrf_report(_mut_test({"status": "errored"}))) > 0))
        check("wild-27-reject-empty-test-name", lambda: _assert_true(len(validate_ctrf_report(_mut_test({"name": ""}))) > 0))
        check("wild-28-merge-empty-plus-real-start-ms", lambda: _assert_eq(merge_ctrf_reports([build_ctrf_report(start_ms=0, stop_ms=0, tests=[]), build_ctrf_report(start_ms=9000, stop_ms=9500, tests=[])])["results"]["summary"]["start"], 9000))
        check("wild-29-merge-preserves-distinct-suites-on-dedup", lambda: _assert_eq(merge_ctrf_reports([
            build_ctrf_report(start_ms=1, stop_ms=2, tests=[{"name": "test_x", "suite": "suite_a", "status": "passed", "duration": 1}]),
            build_ctrf_report(start_ms=2, stop_ms=3, tests=[{"name": "test_x", "suite": "suite_b", "status": "passed", "duration": 1}]),
        ], deduplicate=True)["results"]["summary"]["tests"], 2))
        check("wild-30-merge-deduplicates-same-suite-and-name", lambda: _assert_eq(merge_ctrf_reports([
            build_ctrf_report(start_ms=1, stop_ms=2, tests=[{"name": "test_x", "suite": "suite_a", "status": "failed", "duration": 1}]),
            build_ctrf_report(start_ms=2, stop_ms=3, tests=[{"name": "test_x", "suite": "suite_a", "status": "passed", "duration": 1}]),
        ], deduplicate=True)["results"]["summary"]["passed"], 1))
        check("wild-31-sarif-windows-drive-normalization", lambda: _assert_eq(ctrf_to_sarif(build_ctrf_report(start_ms=1, stop_ms=2, tests=[{"name": "t", "status": "failed", "duration": 1, "filePath": "D:\\work\\tests\\test_w.py", "line": 9}]))["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"], "work/tests/test_w.py"))
        check("wild-32-sarif-zero-line-clamped-to-1", lambda: _assert_eq(ctrf_to_sarif(build_ctrf_report(start_ms=1, stop_ms=2, tests=[{"name": "t", "status": "failed", "duration": 1, "filePath": "t.py", "line": 0}]))["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]["startLine"], 1))

        non_dict = tmp / "arr.json"
        non_dict.write_text("[]", encoding="utf-8")
        null_json = tmp / "null.json"
        null_json.write_text("null", encoding="utf-8")
        bad_bytes = tmp / "bytes.json"
        bad_bytes.write_bytes(b"\x80\x81\xff")
        merged_out = tmp / "merged.json"
        sarif_cli_out = tmp / "cli.sarif"

        check("wild-33-cli-merge-rejects-array-root-exit-2", lambda: _assert_eq(run_cli(["merge", str(non_dict), "-o", str(merged_out), "--json"]), 2))
        check("wild-34-cli-tosarif-rejects-null-root-exit-2", lambda: _assert_eq(run_cli(["to-sarif", str(null_json), "-o", str(sarif_cli_out), "--json"]), 2))
        check("wild-35-cli-validate-rejects-invalid-utf8-exit-2", lambda: _assert_eq(run_cli(["validate", str(bad_bytes), "--json"]), 2))
        check("wild-36-cli-merge-real-ctrf-valid", lambda: _assert_eq(run_cli(["merge", str(ctrf_out), "-o", str(merged_out), "--deduplicate", "--json"]), 0))
        check("wild-37-cli-validate-merged-ctrf-valid", lambda: _assert_eq(run_cli(["validate", str(merged_out), "--json"]), 0))
        check("wild-38-cli-tosarif-merged-ctrf-valid", lambda: _assert_eq(run_cli(["to-sarif", str(merged_out), "-o", str(sarif_cli_out), "--json"]), 0))

    print(f"Verified wild corpus: {passed} pytest-ctrf-report scenarios (lifecycle state machine, collection errors, CTRF invariants, SARIF conversion, and CLI --json) passed 100%.")
    return 0


def _assert_eq(a: object, b: object) -> None:
    assert a == b, f"Expected {a!r} == {b!r}"


def _assert_in(needle: str, hay: str) -> None:
    assert needle in hay, f"Expected {needle!r} in {hay!r}"


def _assert_true(cond: bool) -> None:
    assert cond is True


def _mut_summary(overrides: dict[str, object]) -> dict[str, object]:
    doc = build_ctrf_report(start_ms=10, stop_ms=20, tests=[{"name": "t1", "status": "passed", "duration": 1.0}])
    doc["results"]["summary"].update(overrides)
    return doc


def _mut_test(overrides: dict[str, object]) -> dict[str, object]:
    doc = build_ctrf_report(start_ms=10, stop_ms=20, tests=[{"name": "t1", "status": "passed", "duration": 1.0}])
    doc["results"]["tests"][0].update(overrides)
    return doc


if __name__ == "__main__":
    raise SystemExit(main())

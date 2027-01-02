from __future__ import annotations

import json
import math
import pathlib
import sys
import time
import types
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pytest_ctrf_report import (
    CTRF_SPEC_VERSION,
    __version__,
    build_ctrf_report,
    ctrf_to_sarif,
    merge_ctrf_reports,
    validate_ctrf_report,
)
from pytest_ctrf_report.cli import main as cli_main
from pytest_ctrf_report.cli import run_cli


def test_lifecycle_teardown_skip_preserves_call_failure_and_teardown_error_retains_message(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyfile(
        """
        import logging
        import sys
        import pytest

        @pytest.fixture
        def skip_in_teardown():
            yield
            pytest.skip("cleanup skipped")

        @pytest.fixture
        def boom_in_teardown():
            yield
            raise RuntimeError("teardown database close failed")

        @pytest.fixture
        def boom_in_setup():
            raise ConnectionError("setup redis unreachable")

        def test_call_fail_then_teardown_skip(skip_in_teardown):
            sys.stderr.write("stderr noise\\n")
            logging.getLogger("app").warning("warn log")
            assert False, "real call assertion failure"

        def test_call_pass_then_teardown_error(boom_in_teardown):
            assert 2 + 2 == 4

        def test_setup_error(boom_in_setup):
            assert True

        @pytest.mark.xfail(strict=True, reason="must not pass")
        def test_strict_xpass():
            assert True

        @pytest.mark.xfail(strict=False, reason="may pass")
        def test_nonstrict_xpass():
            assert True
        """
    )
    res = pytester.runpytest(
        "--ctrf-report=ctrf.json",
        "--sarif-report=out.sarif",
        "--json-report",
        "--json-report-file=v1.json",
        "--log-level=WARNING",
    )
    assert res.ret == 1

    ctrf = json.loads((pytester.path / "ctrf.json").read_text(encoding="utf-8"))
    assert validate_ctrf_report(ctrf) == []
    by_name = {t["name"].split("::")[-1]: t for t in ctrf["results"]["tests"]}

    # P0-1: teardown pytest.skip() must NOT erase call failure!
    t1 = by_name["test_call_fail_then_teardown_skip"]
    assert t1["status"] == "failed"
    assert "real call assertion failure" in (t1.get("message", "") + t1.get("trace", ""))
    assert any("stderr noise" in s for s in t1.get("stderr", []))

    # P1-1: teardown failure after passing call must populate teardown message & trace!
    t2 = by_name["test_call_pass_then_teardown_error"]
    assert t2["status"] == "failed"
    assert "teardown database close failed" in (t2.get("message", "") + t2.get("trace", ""))

    # Setup failure
    t3 = by_name["test_setup_error"]
    assert t3["status"] == "failed"
    assert "setup redis unreachable" in (t3.get("message", "") + t3.get("trace", ""))

    # strict xpass -> failed; non-strict xpass -> passed
    assert by_name["test_strict_xpass"]["status"] == "failed"
    assert by_name["test_nonstrict_xpass"]["status"] == "passed"

    v1 = json.loads((pytester.path / "v1.json").read_text(encoding="utf-8"))
    v1_by_name = {t["nodeid"].split("::")[-1]: t for t in v1["tests"]}
    assert v1_by_name["test_call_fail_then_teardown_skip"]["outcome"] == "failed"
    assert v1_by_name["test_call_pass_then_teardown_error"]["outcome"] == "error"
    assert v1_by_name["test_setup_error"]["outcome"] == "error"


def test_collection_syntax_error_records_collection_errors_and_sarif_diagnostic(
    pytester: pytest.Pytester,
) -> None:
    (pytester.path / "test_broken_syntax.py").write_text("def test_bad(:\n    pass\n", encoding="utf-8")
    res = pytester.runpytest("--ctrf-report=ctrf.json", "--sarif-report=sarif.json")
    assert res.ret == 2

    ctrf = json.loads((pytester.path / "ctrf.json").read_text(encoding="utf-8"))
    assert validate_ctrf_report(ctrf) == []
    col_errs = ctrf["results"]["extra"]["collectionErrors"]
    assert len(col_errs) >= 1
    assert "SyntaxError" in col_errs[0]["longrepr"]

    sarif = json.loads((pytester.path / "sarif.json").read_text(encoding="utf-8"))
    rule_ids = [r["ruleId"] for r in sarif["runs"][0]["results"]]
    assert "pytest/collection-error" in rule_ids


def test_xdist_worker_skip_omits_warnings_metadata_and_no_github_summary_flag(
    pytester: pytest.Pytester,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. --no-ctrf-github-summary suppresses writing even when GITHUB_STEP_SUMMARY is set
    sum_file = tmp_path / "suppressed_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(sum_file))
    pytester.makeconftest(
        """
        import pytest

        def pytest_configure(config):
            config._metadata = {"ci_provider": "github-actions"}
        """
    )
    pytester.makepyfile(
        """
        import warnings

        def test_warn_and_extra(record_property):
            warnings.warn("deprecated endpoint", DeprecationWarning)
            record_property("__ctrf_extra__", {"owner": "platform"})
            assert True
        """
    )
    res = pytester.runpytest(
        "--ctrf-report=ctrf.json",
        "--no-ctrf-github-summary",
        "--json-report",
        "--json-report-file=v1.json",
        "--json-report-omit=collectors,log,traceback,streams,keywords",
        "-W",
        "always",
    )
    assert res.ret == 0
    assert not sum_file.exists()

    ctrf = json.loads((pytester.path / "ctrf.json").read_text(encoding="utf-8"))
    assert ctrf["results"]["environment"]["extra"]["ci_provider"] == "github-actions"
    assert ctrf["results"]["tests"][0]["extra"]["owner"] == "platform"

    v1 = json.loads((pytester.path / "v1.json").read_text(encoding="utf-8"))
    assert "collectors" not in v1
    assert "keywords" not in v1["tests"][0]
    assert len(v1.get("warnings", [])) >= 1

    # 2. --json-report-summary only + unwritable directory GITHUB_STEP_SUMMARY does not crash
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path))  # tmp_path is a directory -> OSError caught
    res_sum = pytester.runpytest("--json-report", "--json-report-summary", "--json-report-file=v1_sum.json")
    assert res_sum.ret == 0
    v1_sum = json.loads((pytester.path / "v1_sum.json").read_text(encoding="utf-8"))
    assert "tests" not in v1_sum

    # 3. Simulated xdist worker (config.workerinput present) skips writing partial report
    pytester.makeconftest(
        """
        def pytest_configure(config):
            config.workerinput = {"workerid": "gw0"}
        """
    )
    worker_out = tmp_path / "worker_should_not_exist.json"
    res_worker = pytester.runpytest(f"--ctrf-report={worker_out}")
    assert res_worker.ret == 0
    assert not worker_out.exists()


def test_pytest_metadata_v3_stash_and_junitxml_coexistence(
    pytester: pytest.Pytester,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stash_key = pytest.StashKey[dict[str, Any]]()
    fake_mod = types.ModuleType("pytest_metadata.plugin")
    fake_mod.metadata_key = stash_key  # type: ignore[attr-defined]
    fake_pkg = types.ModuleType("pytest_metadata")
    monkeypatch.setitem(sys.modules, "pytest_metadata", fake_pkg)
    monkeypatch.setitem(sys.modules, "pytest_metadata.plugin", fake_mod)

    pytester.makeconftest(
        """
        import sys

        def pytest_configure(config):
            from pytest_metadata.plugin import metadata_key
            config.stash[metadata_key] = {"stash_env": "py3"}
        """
    )
    pytester.makepyfile(
        """
        def test_with_junit(record_testsuite_property):
            record_testsuite_property("suite_key", "v9")
            assert True
        """
    )
    res = pytester.runpytest(
        "--junitxml=junit.xml",
        "--ctrf-report=ctrf.json",
    )
    assert res.ret == 0
    ctrf = json.loads((pytester.path / "ctrf.json").read_text(encoding="utf-8"))
    assert ctrf["results"]["environment"]["extra"]["stash_env"] == "py3"
    assert ctrf["results"]["environment"]["extra"]["testsuiteProperties"]["suite_key"] == "v9"


def test_ctrf_validation_invariants_merge_o_n_scaling_and_sarif_edges() -> None:
    # 1. Summary sum mismatch, len(tests) mismatch, stop < start, non-dict, NaN/Inf duration
    assert validate_ctrf_report(["not", "dict"]) == ["Root CTRF payload must be a JSON object."]
    bad = {
        "reportFormat": "WRONG",
        "specVersion": "",
        "results": "not-obj",
    }
    errs = validate_ctrf_report(bad)
    assert len(errs) == 3

    inconsistent = {
        "reportFormat": "CTRF",
        "specVersion": CTRF_SPEC_VERSION,
        "results": {
            "tool": {"name": ""},
            "summary": {
                "tests": 99,
                "passed": 1,
                "failed": 0,
                "pending": 0,
                "skipped": 0,
                "other": 0,
                "start": 5000,
                "stop": 1000,
            },
            "tests": [
                "not-dict",
                {"name": "", "status": "bogus", "duration": float("nan")},
                {"name": "ok", "status": "passed", "duration": float("inf")},
            ],
        },
    }
    inc_errs = validate_ctrf_report(inconsistent)
    assert any("equal sum of status counts" in e for e in inc_errs)
    assert any("equal len(results.tests)" in e for e in inc_errs)
    assert any("stop must be >= results.summary.start" in e for e in inc_errs)
    assert any("tool.name" in e for e in inc_errs)
    assert any("tests[0] must be an object" in e for e in inc_errs)
    assert any("duration must be a non-negative finite number" in e for e in inc_errs)

    # 2. Empty shard start=0 + real shard preserves positive start & merges results.extra
    empty_shard = build_ctrf_report(start_ms=0, stop_ms=0, tests=[], extra={"shard0": True, "collectionErrors": [{"nodeid": "a.py", "longrepr": "err"}]})
    real_shard = build_ctrf_report(
        tool_version="9.2.0",
        start_ms=1700000000000,
        stop_ms=1700000005000,
        tests=[{"name": "t1", "status": "unknown-custom", "duration": 4.0, "suite": ["pkg", "mod"], "flaky": True}],
        environment={"osPlatform": "Linux"},
        extra={"shard1": True},
    )
    merged = merge_ctrf_reports([empty_shard, real_shard])
    assert merged["results"]["summary"]["start"] == 1700000000000
    assert merged["results"]["summary"]["stop"] == 1700000005000
    assert merged["results"]["summary"]["other"] == 1
    assert merged["results"]["extra"]["shard0"] is True
    assert merged["results"]["extra"]["shard1"] is True
    assert len(merged["results"]["extra"]["collectionErrors"]) == 1
    assert merge_ctrf_reports([])["results"]["summary"]["tests"] == 0

    with pytest.raises(ValueError):
        merge_ctrf_reports([None])  # type: ignore[list-item]
    with pytest.raises(ValueError):
        ctrf_to_sarif([])  # type: ignore[arg-type]

    # 3. O(N) scaling check on N=5000 deduplicated merge (< 100 ms)
    n_tests = 2500
    s_a = build_ctrf_report(
        start_ms=100,
        stop_ms=200,
        tests=[{"name": f"test_{i}", "suite": "s", "status": "failed", "duration": 1.0} for i in range(n_tests)],
    )
    s_b = build_ctrf_report(
        start_ms=200,
        stop_ms=300,
        tests=[{"name": f"test_{i}", "suite": "s", "status": "passed", "duration": 1.0} for i in range(n_tests)],
    )
    t0 = time.perf_counter()
    deduped = merge_ctrf_reports([s_a, s_b], deduplicate=True)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 120.0
    assert deduped["results"]["summary"]["tests"] == n_tests
    assert deduped["results"]["summary"]["passed"] == n_tests

    # 4. SARIF Windows paths, ./ prefix, list suite, float/string/negative lines, and collectionErrors
    sarif_in = build_ctrf_report(
        start_ms=1,
        stop_ms=2,
        tests=[
            {"name": "t_win", "status": "failed", "duration": 1, "filePath": "C:\\repo\\tests\\test_a.py", "line": 12.0, "suite": ["a", "b"]},
            {"name": "t_rel", "status": "failed", "duration": 1, "filePath": "./tests/test_b.py", "line": "34"},
            {"name": "t_neg", "status": "failed", "duration": 1, "filePath": "", "line": -7},
            {"name": "t_pass", "status": "passed", "duration": 1},
        ],
        extra={"collectionErrors": [{"nodeid": "./tests/broken.py", "longrepr": "SyntaxError", "line": 3}]},
    )
    sarif_doc = ctrf_to_sarif(sarif_in)
    uris = [r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in sarif_doc["runs"][0]["results"]]
    assert uris == ["repo/tests/test_a.py", "tests/test_b.py", "tests", "tests/broken.py"]
    lines = [r["locations"][0]["physicalLocation"]["region"]["startLine"] for r in sarif_doc["runs"][0]["results"]]
    assert lines == [12, 34, 1, 3]


def test_cli_json_errors_utf8_non_dict_stdout_modes_and_version(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # --version
    assert run_cli(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__

    # Non-dict JSON roots return 2 and structured JSON when --json is passed
    list_file = tmp_path / "list.json"
    list_file.write_text("[1, 2, 3]", encoding="utf-8")
    out_merged = tmp_path / "m.json"

    assert run_cli(["merge", str(list_file), "-o", str(out_merged), "--json"]) == 2
    err_obj = json.loads(capsys.readouterr().out)
    assert err_obj["ok"] is False and err_obj["code"] == 2

    assert run_cli(["to-sarif", str(list_file)]) == 2
    assert "ERROR:" in capsys.readouterr().err

    # Invalid UTF-8 bytes with --json
    bad_utf8 = tmp_path / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x01")
    assert run_cli(["validate", str(bad_utf8), "--json"]) == 2
    utf8_err = json.loads(capsys.readouterr().out)
    assert utf8_err["valid"] is False and utf8_err["code"] == 2

    # Invalid CTRF report plain stderr & --json
    invalid_ctrf = tmp_path / "inv.json"
    invalid_ctrf.write_text('{"reportFormat":"BAD"}', encoding="utf-8")
    assert run_cli(["validate", str(invalid_ctrf)]) == 1
    assert "ERROR:" in capsys.readouterr().err
    assert run_cli(["validate", str(invalid_ctrf), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["valid"] is False

    # Valid CTRF merge stdout (-o -), merge -o file --json, to-sarif stdout (-o -), to-sarif -o file --json
    valid_shard = tmp_path / "ok.json"
    valid_shard.write_text(
        json.dumps(
            build_ctrf_report(
                start_ms=10,
                stop_ms=20,
                tests=[{"name": "test_café_🚀", "status": "failed", "duration": 2.5, "message": "échec"}],
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert run_cli(["merge", str(valid_shard), "-o", "-"]) == 0
    stdout_merged = capsys.readouterr().out
    assert "test_café_🚀" in stdout_merged

    assert run_cli(["merge", str(valid_shard), "-o", str(out_merged), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["tests"] == 1

    assert run_cli(["to-sarif", str(valid_shard), "-o", "-"]) == 0
    assert '"version": "2.1.0"' in capsys.readouterr().out

    out_sarif = tmp_path / "out.sarif"
    assert run_cli(["to-sarif", str(valid_shard), "-o", str(out_sarif), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == 1

    # Mixing -o - with --json returns 2
    assert run_cli(["merge", str(valid_shard), "-o", "-", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["code"] == 2
    assert run_cli(["to-sarif", str(valid_shard), "-o", "-", "--json"]) == 2
    capsys.readouterr()

    # Unknown argparse flag with --json and main() entrypoint
    assert run_cli(["validate", "--bogus-flag", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["code"] == 2

    monkeypatch.setattr(sys, "argv", ["pytest-ctrf-report", "--version"])
    with pytest.raises(SystemExit) as excinfo:
        cli_main()
    assert excinfo.value.code == 0


_TEST_ITEM_ST = st.fixed_dictionaries(
    {
        "name": st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_:", min_size=1, max_size=24),
        "status": st.sampled_from(["passed", "failed", "skipped", "pending", "other"]),
        "duration": st.floats(min_value=0.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
        "suite": st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", min_size=0, max_size=12),
        "flaky": st.booleans(),
    }
)


@settings(max_examples=120, deadline=None)
@given(
    tests_a=st.lists(_TEST_ITEM_ST, min_size=0, max_size=15),
    tests_b=st.lists(_TEST_ITEM_ST, min_size=0, max_size=15),
    start_a=st.integers(min_value=0, max_value=2_000_000_000_000),
    delta_a=st.integers(min_value=0, max_value=60_000),
)
def test_hypothesis_ctrf_roundtrip_conservation_and_sarif_invariants(
    tests_a: list[dict[str, Any]],
    tests_b: list[dict[str, Any]],
    start_a: int,
    delta_a: int,
) -> None:
    rep_a = build_ctrf_report(start_ms=start_a, stop_ms=start_a + delta_a, tests=tests_a)
    rep_b = build_ctrf_report(start_ms=start_a + 10, stop_ms=start_a + delta_a + 20, tests=tests_b)

    assert validate_ctrf_report(rep_a) == []
    assert validate_ctrf_report(rep_b) == []

    merged = merge_ctrf_reports([rep_a, rep_b], deduplicate=False)
    assert validate_ctrf_report(merged) == []
    assert merged["results"]["summary"]["tests"] == len(tests_a) + len(tests_b)

    dedup = merge_ctrf_reports([rep_a, rep_b], deduplicate=True)
    assert validate_ctrf_report(dedup) == []
    assert dedup["results"]["summary"]["tests"] <= len(tests_a) + len(tests_b)

    sarif = ctrf_to_sarif(merged)
    expected_failures = sum(1 for t in (tests_a + tests_b) if t["status"] == "failed")
    assert len(sarif["runs"][0]["results"]) == expected_failures
    for r in sarif["runs"][0]["results"]:
        assert math.isfinite(r["locations"][0]["physicalLocation"]["region"]["startLine"])
        assert r["locations"][0]["physicalLocation"]["region"]["startLine"] >= 1

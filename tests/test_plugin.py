from __future__ import annotations

import json
import pathlib
import pytest

from pytest_ctrf_report.cli import run_cli
from pytest_ctrf_report.ctrf import validate_ctrf_report


def test_ctrf_and_v1_json_report_end_to_end(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        import pytest

        @pytest.fixture(autouse=True, scope="session")
        def add_suite_meta(record_testsuite_property):
            record_testsuite_property("ci_shard", "2/4")
            record_testsuite_property("commit_sha", "abc1234")

        @pytest.mark.smoke
        def test_passing(record_property, json_report_extra):
            record_property("ticket", "PROJ-101")
            json_report_extra["latency_ms"] = 12.4
            print("hello stdout")
            assert 1 + 1 == 2

        def test_failing():
            x = 41
            assert x == 42, "expected answer to life"

        @pytest.mark.skip(reason="not on linux")
        def test_skipped():
            pass

        @pytest.mark.xfail(reason="known upstream bug")
        def test_expected_fail():
            assert False
        """
    )
    res = pytester.runpytest(
        "--ctrf-report=ctrf.json",
        "--sarif-report=out.sarif",
        "--json-report",
        "--json-report-file=v1.json",
    )
    assert res.ret == 1

    ctrf = json.loads((pytester.path / "ctrf.json").read_text(encoding="utf-8"))
    assert validate_ctrf_report(ctrf) == []
    summary = ctrf["results"]["summary"]
    assert summary["tests"] == 4
    assert summary["passed"] == 1
    assert summary["failed"] == 1
    assert summary["skipped"] == 2
    suite_props = ctrf["results"]["environment"]["extra"]["testsuiteProperties"]
    assert suite_props == {"ci_shard": "2/4", "commit_sha": "abc1234"}

    t_pass = next(t for t in ctrf["results"]["tests"] if t["name"].endswith("test_passing"))
    assert "smoke" in t_pass["tags"]
    assert t_pass["extra"]["latency_ms"] == 12.4
    assert t_pass["extra"]["userProperties"] == [{"ticket": "PROJ-101"}]
    assert any("hello stdout" in s for s in t_pass["stdout"])

    v1 = json.loads((pytester.path / "v1.json").read_text(encoding="utf-8"))
    assert v1["exitcode"] == 1
    assert v1["testsuite_properties"] == {"ci_shard": "2/4", "commit_sha": "abc1234"}
    assert v1["summary"]["passed"] == 1
    assert v1["summary"]["failed"] == 1
    assert v1["summary"]["skipped"] == 1
    assert v1["summary"]["xfailed"] == 1

    sarif = json.loads((pytester.path / "out.sarif").read_text(encoding="utf-8"))
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"][0]["results"]) == 1
    assert "expected answer to life" in sarif["runs"][0]["results"][0]["message"]["text"]


def test_stdout_streaming_and_modify_hook(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(
        """
        def pytest_json_modifyreport(json_report):
            json_report["custom_tag"] = "verified"
        """
    )
    pytester.makepyfile(
        """
        def test_ok():
            assert True
        """
    )
    res = pytester.runpytest("--json-report", "--json-report-file=-", "-q")
    assert res.ret == 0
    raw = "\n".join(res.outlines)
    start_idx = raw.find("{")
    end_idx = raw.rfind("}")
    assert start_idx != -1 and end_idx > start_idx
    parsed = json.loads(raw[start_idx : end_idx + 1])
    assert parsed["custom_tag"] == "verified"
    assert parsed["summary"]["passed"] == 1


def test_rerun_flaky_tracking_and_xdist_worker_skip(pytester: pytest.Pytester) -> None:
    # Simulate rerun logreport emission before final pass
    pytester.makeconftest(
        """
        import pytest

        def pytest_runtest_protocol(item, nextitem):
            plugin = item.config._ctrf_json_plugin
            fake_rerun = pytest.TestReport(
                nodeid=item.nodeid,
                location=item.location,
                keywords={k: 1 for k in item.keywords},
                outcome="rerun",
                longrepr="transient timeout",
                when="call",
                duration=0.05,
            )
            plugin.pytest_runtest_logreport(fake_rerun)
            return None
        """
    )
    pytester.makepyfile("def test_flaky(): assert True\n")
    res = pytester.runpytest("--ctrf-report=flaky.json", "--json-report", "--json-report-file=v1_flaky.json")
    assert res.ret == 0
    ctrf = json.loads((pytester.path / "flaky.json").read_text(encoding="utf-8"))
    assert ctrf["results"]["summary"]["flaky"] == 1
    assert ctrf["results"]["tests"][0]["retries"] == 1
    assert ctrf["results"]["tests"][0]["flaky"] is True

    v1 = json.loads((pytester.path / "v1_flaky.json").read_text(encoding="utf-8"))
    assert v1["summary"]["rerun"] == 1
    assert len(v1["tests"][0]["rerun_phases"]) == 1


def test_cli_merge_validate_and_to_sarif(tmp_path: pathlib.Path) -> None:
    s1 = tmp_path / "s1.json"
    s2 = tmp_path / "s2.json"
    merged = tmp_path / "merged.json"
    sarif_out = tmp_path / "merged.sarif"

    s1.write_text(
        json.dumps(
            {
                "reportFormat": "CTRF",
                "specVersion": "0.0.4",
                "results": {
                    "tool": {"name": "pytest", "version": "9.2.0"},
                    "summary": {"tests": 1, "passed": 1, "failed": 0, "pending": 0, "skipped": 0, "other": 0, "start": 1000, "stop": 1500},
                    "tests": [{"name": "t1", "status": "passed", "duration": 12.0}],
                },
            }
        ),
        encoding="utf-8",
    )
    s2.write_text(
        json.dumps(
            {
                "reportFormat": "CTRF",
                "specVersion": "0.0.4",
                "results": {
                    "tool": {"name": "pytest", "version": "9.2.0"},
                    "summary": {"tests": 1, "passed": 0, "failed": 1, "pending": 0, "skipped": 0, "other": 0, "start": 1100, "stop": 1900},
                    "tests": [{"name": "t2", "status": "failed", "duration": 45.0, "message": "boom", "filePath": "tests/test_app.py", "line": 22}],
                },
            }
        ),
        encoding="utf-8",
    )

    assert run_cli(["merge", str(s1), str(s2), "-o", str(merged)]) == 0
    assert run_cli(["validate", str(merged)]) == 0
    m = json.loads(merged.read_text(encoding="utf-8"))
    assert m["results"]["summary"]["tests"] == 2
    assert m["results"]["summary"]["start"] == 1000
    assert m["results"]["summary"]["stop"] == 1900

    assert run_cli(["to-sarif", str(merged), "-o", str(sarif_out)]) == 0
    s = json.loads(sarif_out.read_text(encoding="utf-8"))
    assert len(s["runs"][0]["results"]) == 1
    assert s["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]["startLine"] == 22


def test_github_step_summary_written(pytester, tmp_path, monkeypatch):
    summary_file = tmp_path / "step_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    pytester.makepyfile("def test_ok(): assert 1 + 1 == 2\n")
    res = pytester.runpytest("--json-report", f"--json-report-file={tmp_path / 'out.json'}")
    res.assert_outcomes(passed=1)
    text = summary_file.read_text(encoding="utf-8")
    assert "<!-- vovanmix-oss:pytest-ctrf-report -->" in text
    assert "| 1 | 1 | 0 | 0 |" in text


def test_json_v1_traceback_entries_and_parametrized_keywords(pytester, tmp_path):
    out_json = tmp_path / "report.json"
    pytester.makepyfile(
        """
        import pytest

        def helper_boom():
            raise ValueError("station feed offline")

        @pytest.mark.parametrize("tag", ["aksu.Aksu::aral"])
        def test_update(tag):
            helper_boom()
        """
    )
    res = pytester.runpytest("--json-report", f"--json-report-file={out_json}")
    res.assert_outcomes(failed=1)
    data = json.loads(out_json.read_text(encoding="utf-8"))
    t = data["tests"][0]
    assert t["keywords"][0] == "test_update[aksu.Aksu::aral]"
    tb = t["call"]["traceback"]
    assert isinstance(tb, list) and len(tb) >= 2
    assert all({"path", "lineno", "message"} <= set(frame.keys()) for frame in tb)
    assert "ValueError" in t["call"]["crash"]["message"]

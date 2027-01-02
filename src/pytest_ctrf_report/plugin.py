from __future__ import annotations

import json
import os
import pathlib
import platform
import re
import sys
import time
import warnings
from collections.abc import Callable
from typing import Any

import pytest

from .ctrf import build_ctrf_report
from .sarif import ctrf_to_sarif

_TAG_MARKER_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _safe_one_based_lineno(raw_zero_based: Any, fallback: int = 1) -> int:
    if isinstance(raw_zero_based, int) and not isinstance(raw_zero_based, bool):
        return max(1, raw_zero_based + 1)
    return max(1, fallback)


def _extract_pytest_metadata(config: pytest.Config) -> dict[str, Any]:
    # Compatible with pytest-metadata 3.x (StashKey) AND 2.x (config._metadata)
    try:
        from pytest_metadata.plugin import metadata_key  # type: ignore[import-not-found]

        md = config.stash.get(metadata_key, None)
        if isinstance(md, dict):
            return dict(md)
    except Exception:
        pass
    legacy = getattr(config, "_metadata", None)
    if isinstance(legacy, dict):
        return dict(legacy)
    return {}


class JsonReportHooks:
    @pytest.hookspec
    def pytest_json_modifyreport(self, json_report: dict[str, Any]) -> None:
        """Called right before writing the JSON v1 report."""


def pytest_addhooks(pluginmanager: pytest.PytestPluginManager) -> None:
    pluginmanager.add_hookspecs(JsonReportHooks)


def _safe_addoption(group: Any, *args: Any, **kwargs: Any) -> None:
    try:
        group.addoption(*args, **kwargs)
    except ValueError:
        pass


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("ctrf-report", "CTRF, JSON v1, and SARIF test reporting")
    _safe_addoption(
        group,
        "--ctrf-report",
        action="store",
        dest="ctrf_report_file",
        default=None,
        help="Write CTRF v0.0.4 JSON report to path (use '-' for stdout).",
    )
    _safe_addoption(
        group,
        "--sarif-report",
        action="store",
        dest="sarif_report_file",
        default=None,
        help="Write OASIS SARIF 2.1.0 test failure report to path (use '-' for stdout).",
    )
    _safe_addoption(
        group,
        "--ctrf-github-summary",
        action="store_true",
        dest="ctrf_github_summary",
        default=False,
        help="Append CTRF Markdown test summary to $GITHUB_STEP_SUMMARY.",
    )
    _safe_addoption(
        group,
        "--no-ctrf-github-summary",
        action="store_true",
        dest="no_ctrf_github_summary",
        default=False,
        help="Disable automatic $GITHUB_STEP_SUMMARY Markdown table emission.",
    )
    # Drop-in pytest-json-report v1 options (isolated per option if legacy plugin is co-installed)
    _safe_addoption(
        group,
        "--json-report",
        action="store_true",
        dest="json_report",
        default=False,
        help="Create JSON v1 test report (pytest-json-report compatible).",
    )
    _safe_addoption(
        group,
        "--json-report-file",
        action="store",
        dest="json_report_file",
        default=".report.json",
        help="Target path for JSON v1 report (use '-' for stdout).",
    )
    _safe_addoption(
        group,
        "--json-report-summary",
        action="store_true",
        dest="json_report_summary",
        default=False,
        help="Only emit summary section in JSON v1 report.",
    )
    _safe_addoption(
        group,
        "--json-report-omit",
        action="append",
        dest="json_report_omit",
        default=[],
        help="Sections to omit in JSON v1 report (collectors, log, traceback, streams, warnings, keywords).",
    )


class CtrfJsonReportPlugin:
    def __init__(self, config: pytest.Config) -> None:
        self.config = config
        self.start_time: float = time.time()
        self.tests_by_nodeid: dict[str, dict[str, Any]] = {}
        self.collectors: list[dict[str, Any]] = []
        self.collection_errors: list[dict[str, Any]] = []
        self.warnings_list: list[dict[str, Any]] = []
        self.extra_by_nodeid: dict[str, dict[str, Any]] = {}
        self.item_meta: dict[str, dict[str, Any]] = {}

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        self.start_time = time.time()

    @pytest.fixture
    def json_report_extra(self, request: pytest.FixtureRequest) -> dict[str, Any]:
        slot = self.extra_by_nodeid.setdefault(request.node.nodeid, {})
        return slot

    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        for item in items:
            tags: list[str] = []
            for mark in item.iter_markers():
                if _TAG_MARKER_RE.match(mark.name):
                    tags.append(mark.name)
            fspath, lineno, domain = item.location
            self.item_meta[item.nodeid] = {
                "filePath": str(fspath).replace("\\", "/"),
                "line": _safe_one_based_lineno(lineno, 1),
                "domain": str(domain),
                "tags": sorted(set(tags)),
                "keywords": [item.name] + [k for k in item.keywords.keys() if k != item.name],
            }

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        entry: dict[str, Any] = {
            "nodeid": report.nodeid,
            "outcome": report.outcome,
            "result": [
                {"nodeid": getattr(x, "nodeid", ""), "type": x.__class__.__name__}
                for x in getattr(report, "result", [])
            ],
        }
        if report.failed:
            longrepr_text = str(report.longrepr) if report.longrepr else f"Collection failed: {report.nodeid}"
            entry["longrepr"] = longrepr_text
            self.collection_errors.append({"nodeid": report.nodeid, "longrepr": longrepr_text})
        self.collectors.append(entry)

    def pytest_warning_recorded(
        self,
        warning_message: warnings.WarningMessage,
        when: str,
        nodeid: str,
        location: tuple[str, int, str] | None,
    ) -> None:
        self.warnings_list.append(
            {
                "message": str(warning_message.message),
                "category": warning_message.category.__name__,
                "when": when,
                "filename": warning_message.filename,
                "lineno": warning_message.lineno,
                "nodeid": nodeid,
            }
        )

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        rec = self.tests_by_nodeid.get(report.nodeid)
        now = time.time()
        if rec is None:
            meta = self.item_meta.get(report.nodeid, {})
            bracket_idx = report.nodeid.find("[")
            if bracket_idx != -1:
                parts = report.nodeid[:bracket_idx].split("::")
                parts[-1] = parts[-1] + report.nodeid[bracket_idx:]
            else:
                parts = report.nodeid.split("::")
            file_part = parts[0].replace("\\", "/")
            line_no = _safe_one_based_lineno(report.location[1], int(meta.get("line", 1)))
            rec = {
                "nodeid": report.nodeid,
                "lineno": line_no,
                "filePath": meta.get("filePath") or file_part,
                "suite": "::".join(parts[:-1]) if len(parts) > 1 else file_part,
                "name": parts[-1] if parts else report.nodeid,
                "tags": meta.get("tags", []),
                "keywords": (
                    meta["keywords"]
                    if "keywords" in meta
                    else (
                        [parts[-1]] + [k for k in getattr(report, "keywords", {}).keys() if k != parts[-1]]
                        if parts
                        else list(getattr(report, "keywords", {}).keys())
                    )
                ),
                "outcome": "passed",
                "phases": {},
                "rerun_phases": [],
                "reruns": 0,
                "user_properties": [],
                "start": now - float(getattr(report, "duration", 0.0)),
                "stop": now,
            }
            self.tests_by_nodeid[report.nodeid] = rec

        rec["stop"] = now
        if getattr(report, "user_properties", None):
            props = [{str(k): v} for k, v in report.user_properties]
            rec["user_properties"] = props

        phase_data: dict[str, Any] = {
            "duration": float(getattr(report, "duration", 0.0)),
            "outcome": report.outcome,
        }
        if report.capstdout:
            phase_data["stdout"] = report.capstdout
        if report.capstderr:
            phase_data["stderr"] = report.capstderr
        if report.caplog:
            phase_data["log"] = report.caplog
        if report.longrepr:
            phase_data["longrepr"] = str(report.longrepr)
            crash = getattr(report.longrepr, "reprcrash", None)
            if crash is not None:
                phase_data["crash"] = {
                    "path": str(getattr(crash, "path", "")),
                    "lineno": int(getattr(crash, "lineno", 0) or 0),
                    "message": str(getattr(crash, "message", "")),
                }
            reprtb = getattr(report.longrepr, "reprtraceback", None)
            if reprtb is not None and getattr(reprtb, "reprentries", None):
                tb_entries: list[dict[str, Any]] = []
                for entry in reprtb.reprentries:
                    loc = getattr(entry, "reprfileloc", None)
                    if loc is not None:
                        tb_entries.append(
                            {
                                "path": str(getattr(loc, "path", "")),
                                "lineno": int(getattr(loc, "lineno", 0) or 0),
                                "message": str(getattr(loc, "message", "")),
                            }
                        )
                if tb_entries:
                    phase_data["traceback"] = tb_entries
            elif crash is not None:
                phase_data["traceback"] = [dict(phase_data["crash"])]

        # Handle pytest-rerunfailures cleanly without clobbering retry history
        if str(report.outcome) == "rerun":
            rec["reruns"] += 1
            rec["rerun_phases"].append({"when": report.when, **phase_data})
            return

        rec["phases"][report.when] = phase_data

        # Compute aggregate outcome matching pytest semantics (never overwrite prior failure/error with teardown skip!)
        wasxfail = hasattr(report, "wasxfail")
        if report.failed:
            if wasxfail:
                rec["strict_xpass"] = True
                rec["outcome"] = "xpassed"
            elif report.when != "call" and rec["outcome"] != "failed":
                rec["outcome"] = "error" if report.when in ("setup", "teardown") else "failed"
            else:
                rec["outcome"] = "failed"
        elif report.skipped:
            if rec["outcome"] not in ("failed", "error") and not rec.get("strict_xpass"):
                rec["outcome"] = "xfailed" if wasxfail else "skipped"
        elif report.passed and report.when == "call":
            if rec["outcome"] not in ("failed", "error"):
                rec["outcome"] = "xpassed" if wasxfail else "passed"

    def _collect_testsuite_properties(self) -> dict[str, Any]:
        props: dict[str, Any] = {}
        raw_xml = getattr(self.config, "_xml", None)
        if raw_xml is not None and hasattr(raw_xml, "global_properties"):
            for k, v in getattr(raw_xml, "global_properties", []):
                props[str(k)] = v
        custom = getattr(self.config, "_ctrf_testsuite_properties", None)
        if isinstance(custom, list):
            for k, v in custom:
                props[str(k)] = v
        return props

    @pytest.fixture(scope="session")
    def record_testsuite_property(self, request: pytest.FixtureRequest) -> Callable[[str, object], None]:
        store: list[tuple[str, Any]] = getattr(request.config, "_ctrf_testsuite_properties", [])
        setattr(request.config, "_ctrf_testsuite_properties", store)

        def _recorder(name: str, value: object) -> None:
            store.append((str(name), value))
            raw_xml = getattr(request.config, "_xml", None)
            if raw_xml is not None and hasattr(raw_xml, "add_global_property"):
                raw_xml.add_global_property(name, value)

        return _recorder

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int | pytest.ExitCode) -> None:
        # Skip partial writes on pytest-xdist worker processes; controller receives all reports
        if hasattr(self.config, "workerinput"):
            return

        stop_time = time.time()
        duration_s = max(0.0, stop_time - self.start_time)
        metadata = _extract_pytest_metadata(self.config)
        suite_props = self._collect_testsuite_properties()

        env_info: dict[str, Any] = {
            "testRunnerName": "pytest",
            "testRunnerVersion": pytest.__version__,
            "osPlatform": platform.system(),
            "osRelease": platform.release(),
            "pythonVersion": platform.python_version(),
        }
        if metadata:
            env_info["extra"] = dict(metadata)
        if suite_props:
            env_info["extra"] = {**env_info.get("extra", {}), "testsuiteProperties": suite_props}

        ctrf_tests: list[dict[str, Any]] = []
        v1_tests: list[dict[str, Any]] = []
        v1_summary: dict[str, int] = {
            "passed": 0,
            "failed": 0,
            "error": 0,
            "skipped": 0,
            "xfailed": 0,
            "xpassed": 0,
            "rerun": 0,
            "total": len(self.tests_by_nodeid),
            "collected": int(getattr(session, "testscollected", len(self.tests_by_nodeid))),
        }

        omits: set[str] = set()
        for item in self.config.getoption("json_report_omit", default=[]) or []:
            for sub in str(item).split(","):
                if sub.strip():
                    omits.add(sub.strip())

        for nodeid, rec in self.tests_by_nodeid.items():
            outcome = rec["outcome"]
            v1_summary[outcome] = v1_summary.get(outcome, 0) + 1
            v1_summary["rerun"] += int(rec["reruns"])

            phases = rec["phases"]
            total_dur_s = sum(float(p.get("duration", 0.0)) for p in phases.values())
            flaky = bool(rec["reruns"] > 0 and outcome in ("passed", "xpassed") and not rec.get("strict_xpass"))

            if outcome == "xpassed" and rec.get("strict_xpass"):
                ctrf_status = "failed"
            elif outcome in ("passed", "xpassed"):
                ctrf_status = "passed"
            elif outcome in ("failed", "error"):
                ctrf_status = "failed"
            elif outcome in ("skipped", "xfailed"):
                ctrf_status = "skipped"
            else:
                ctrf_status = "other"

            # Select the actual failed phase so teardown failures retain their exception message & traceback!
            fail_phase: dict[str, Any] = next(
                (
                    phases[k]
                    for k in ("call", "setup", "teardown")
                    if k in phases and phases[k].get("outcome") == "failed"
                ),
                {},
            )
            crash = fail_phase.get("crash") or {}
            message = crash.get("message")
            trace = fail_phase.get("longrepr")
            stdout_lines = [p["stdout"] for p in phases.values() if p.get("stdout")]
            stderr_lines = [p["stderr"] for p in phases.values() if p.get("stderr")]

            extra = dict(self.extra_by_nodeid.get(nodeid, {}))
            raw_uprops = rec.get("user_properties") or []
            clean_uprops: list[dict[str, Any]] = []
            for prop in raw_uprops:
                if isinstance(prop, dict) and "__ctrf_extra__" in prop and isinstance(prop["__ctrf_extra__"], dict):
                    extra = {**prop["__ctrf_extra__"], **extra}
                    rem = {k: v for k, v in prop.items() if k != "__ctrf_extra__"}
                    if rem:
                        clean_uprops.append(rem)
                else:
                    clean_uprops.append(prop)

            ctrf_entry: dict[str, Any] = {
                "name": nodeid,
                "status": ctrf_status,
                "duration": round(total_dur_s * 1000.0, 3),
                "start": int(rec["start"] * 1000),
                "stop": int(rec["stop"] * 1000),
                "suite": rec["suite"],
                "filePath": rec["filePath"],
                "line": rec["lineno"],
                "retries": rec["reruns"],
                "flaky": flaky,
            }
            if rec["tags"]:
                ctrf_entry["tags"] = rec["tags"]
            if ctrf_status == "failed":
                if message:
                    ctrf_entry["message"] = message
                if trace:
                    ctrf_entry["trace"] = trace
            if stdout_lines:
                ctrf_entry["stdout"] = stdout_lines
            if stderr_lines:
                ctrf_entry["stderr"] = stderr_lines
            if extra or clean_uprops:
                ctrf_entry["extra"] = {
                    **extra,
                    **({"userProperties": clean_uprops} if clean_uprops else {}),
                }
            ctrf_tests.append(ctrf_entry)

            v1_entry: dict[str, Any] = {
                "nodeid": nodeid,
                "lineno": rec["lineno"],
                "outcome": outcome,
                "duration": round(total_dur_s, 6),
                "reruns": rec["reruns"],
                "flaky": flaky,
            }
            if "keywords" not in omits:
                v1_entry["keywords"] = rec["keywords"]
            if clean_uprops:
                v1_entry["user_properties"] = clean_uprops
            if extra:
                v1_entry["metadata"] = extra
            for phase_name in ("setup", "call", "teardown"):
                if phase_name in phases:
                    p_copy = dict(phases[phase_name])
                    if "streams" in omits:
                        p_copy.pop("stdout", None)
                        p_copy.pop("stderr", None)
                    if "log" in omits:
                        p_copy.pop("log", None)
                    if "traceback" in omits:
                        p_copy.pop("longrepr", None)
                        p_copy.pop("traceback", None)
                    v1_entry[phase_name] = p_copy
            if rec["rerun_phases"]:
                v1_entry["rerun_phases"] = rec["rerun_phases"]
            v1_tests.append(v1_entry)

        ctrf_extra: dict[str, Any] | None = (
            {"collectionErrors": list(self.collection_errors)} if self.collection_errors else None
        )
        ctrf_payload = build_ctrf_report(
            tool_name="pytest",
            tool_version=pytest.__version__,
            start_ms=int(self.start_time * 1000),
            stop_ms=int(stop_time * 1000),
            tests=ctrf_tests,
            environment=env_info,
            extra=ctrf_extra,
        )

        ctrf_target = self.config.getoption("ctrf_report_file", default=None)
        if ctrf_target:
            self._write_output(str(ctrf_target), ctrf_payload)

        sarif_target = self.config.getoption("sarif_report_file", default=None)
        if sarif_target:
            sarif_payload = ctrf_to_sarif(ctrf_payload)
            self._write_output(str(sarif_target), sarif_payload)

        gh_summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        no_gh_summary = bool(self.config.getoption("no_ctrf_github_summary", default=False))
        json_report_enabled = bool(self.config.getoption("json_report", default=False))
        if (
            gh_summary_path
            and not no_gh_summary
            and (
                bool(self.config.getoption("ctrf_github_summary", default=False))
                or bool(ctrf_target)
                or bool(sarif_target)
                or json_report_enabled
            )
        ):
            s = ctrf_payload["results"]["summary"]
            md_lines = [
                "<!-- vovanmix-oss:pytest-ctrf-report -->",
                "### Pytest CTRF Summary (`pytest-ctrf-report`)",
                "",
                "| Total | Passed | Failed | Skipped | Duration |",
                "| ---: | ---: | ---: | ---: | ---: |",
                f"| {s['tests']} | {s['passed']} | {s['failed']} | {s['skipped']} | {(s['stop'] - s['start']) / 1000:.2f}s |",
                "",
            ]
            try:
                with open(gh_summary_path, "a", encoding="utf-8") as fh:
                    fh.write("\n".join(md_lines) + "\n")
            except OSError:
                pass

        if json_report_enabled:
            v1_payload: dict[str, Any] = {
                "created": stop_time,
                "duration": round(duration_s, 6),
                "exitcode": int(exitstatus),
                "root": str(self.config.rootpath),
                "environment": metadata,
                "testsuite_properties": suite_props,
                "summary": {k: v for k, v in v1_summary.items() if v > 0 or k in ("total", "collected")},
            }
            if not self.config.getoption("json_report_summary", default=False):
                if "collectors" not in omits:
                    v1_payload["collectors"] = self.collectors
                v1_payload["tests"] = v1_tests
                if "warnings" not in omits and self.warnings_list:
                    v1_payload["warnings"] = self.warnings_list

            self.config.hook.pytest_json_modifyreport(json_report=v1_payload)

            v1_target = str(self.config.getoption("json_report_file", default=".report.json") or ".report.json")
            self._write_output(v1_target, v1_payload)

    @staticmethod
    def _write_output(target: str, payload: dict[str, Any]) -> None:
        serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        if target == "-":
            sys.stdout.write(serialized)
            sys.stdout.flush()
            return
        path = pathlib.Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
        tmp.write_text(serialized, encoding="utf-8")
        tmp.replace(path)


def pytest_configure(config: pytest.Config) -> None:
    plugin = CtrfJsonReportPlugin(config)
    config._ctrf_json_plugin = plugin  # type: ignore[attr-defined]
    config.pluginmanager.register(plugin, "ctrf_json_report_instance")

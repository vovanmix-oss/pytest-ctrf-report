from __future__ import annotations

import math

import datetime
import uuid
from typing import Any

CTRF_SPEC_VERSION = "0.0.4"


def build_ctrf_report(
    *,
    tool_name: str = "pytest",
    tool_version: str | None = None,
    start_ms: int,
    stop_ms: int,
    tests: list[dict[str, Any]],
    environment: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    counts = {
        "tests": len(tests),
        "passed": 0,
        "failed": 0,
        "pending": 0,
        "skipped": 0,
        "other": 0,
    }
    flaky_count = 0
    suites: set[str] = set()

    for t in tests:
        status = t.get("status", "other")
        if status in counts:
            counts[status] += 1
        else:
            counts["other"] += 1
        if t.get("flaky"):
            flaky_count += 1
        suite = t.get("suite")
        if isinstance(suite, str) and suite:
            suites.add(suite)
        elif isinstance(suite, list) and suite:
            suites.add("/".join(str(x) for x in suite))

    summary: dict[str, Any] = {
        **counts,
        "flaky": flaky_count,
        "suites": len(suites),
        "start": start_ms,
        "stop": stop_ms,
    }

    tool_obj: dict[str, Any] = {"name": tool_name}
    if tool_version:
        tool_obj["version"] = tool_version

    results: dict[str, Any] = {
        "tool": tool_obj,
        "summary": summary,
        "tests": tests,
    }
    if environment:
        results["environment"] = environment
    if extra:
        results["extra"] = extra

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "reportFormat": "CTRF",
        "specVersion": CTRF_SPEC_VERSION,
        "reportId": str(uuid.uuid4()),
        "timestamp": now_iso,
        "generatedBy": "pytest-ctrf-report",
        "results": results,
    }


def validate_ctrf_report(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["Root CTRF payload must be a JSON object."]
    if data.get("reportFormat") != "CTRF":
        errors.append("reportFormat must equal 'CTRF'.")
    if not isinstance(data.get("specVersion"), str):
        errors.append("specVersion must be a string.")
    results = data.get("results")
    if not isinstance(results, dict):
        errors.append("results must be an object.")
        return errors
    tool = results.get("tool")
    if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
        errors.append("results.tool.name must be a non-empty string.")
    summary = results.get("summary")
    if not isinstance(summary, dict):
        errors.append("results.summary must be an object.")
    else:
        for req_key in ("tests", "passed", "failed", "pending", "skipped", "other", "start", "stop"):
            val = summary.get(req_key)
            if not isinstance(val, int) or isinstance(val, bool) or val < 0:
                errors.append(f"results.summary.{req_key} must be a non-negative integer.")
    tests = results.get("tests")
    if not isinstance(tests, list):
        errors.append("results.tests must be a list.")
    else:
        valid_statuses = {"passed", "failed", "skipped", "pending", "other"}
        for idx, t in enumerate(tests):
            if not isinstance(t, dict):
                errors.append(f"results.tests[{idx}] must be an object.")
                continue
            if not isinstance(t.get("name"), str) or not t["name"]:
                errors.append(f"results.tests[{idx}].name must be a non-empty string.")
            if t.get("status") not in valid_statuses:
                errors.append(f"results.tests[{idx}].status invalid: {t.get('status')!r}.")
            if not (isinstance(t.get("duration"), (int, float)) and not isinstance(t.get("duration"), bool) and math.isfinite(float(t.get("duration")))) or t["duration"] < 0:
                errors.append(f"results.tests[{idx}].duration must be a non-negative number.")
    return errors


def merge_ctrf_reports(reports: list[dict[str, Any]], *, deduplicate: bool = False) -> dict[str, Any]:
    if not reports:
        return build_ctrf_report(start_ms=0, stop_ms=0, tests=[])
    merged_tests: list[dict[str, Any]] = []
    starts: list[int] = []
    stops: list[int] = []
    tool_name = "pytest"
    tool_version: str | None = None
    merged_env: dict[str, Any] = {}

    for rep in reports:
        res = rep.get("results", {})
        if not isinstance(res, dict):
            continue
        tool = res.get("tool", {})
        if isinstance(tool, dict):
            tool_name = str(tool.get("name") or tool_name)
            if tool.get("version") and not tool_version:
                tool_version = str(tool["version"])
        summ = res.get("summary", {})
        if isinstance(summ, dict):
            st = summ.get("start")
            if isinstance(st, int) and not isinstance(st, bool):
                starts.append(st)
            sp = summ.get("stop")
            if isinstance(sp, int) and not isinstance(sp, bool):
                stops.append(sp)
        env = res.get("environment")
        if isinstance(env, dict):
            for k, v in env.items():
                merged_env.setdefault(k, v)
        tests = res.get("tests", [])
        if isinstance(tests, list):
            for item in (t for t in tests if isinstance(t, dict)):
                if deduplicate:
                    existing_idx = next((idx for idx, x in enumerate(merged_tests) if x.get("name") == item.get("name")), None)
                    if existing_idx is not None:
                        merged_tests[existing_idx] = item
                        continue
                merged_tests.append(item)

    return build_ctrf_report(
        tool_name=tool_name,
        tool_version=tool_version,
        start_ms=min(starts) if starts else 0,
        stop_ms=max(stops) if stops else 0,
        tests=merged_tests,
        environment=merged_env or None,
    )

from __future__ import annotations

import datetime
import math
import uuid
from typing import Any, TypeGuard

CTRF_SPEC_VERSION = "1.0.0"
_STATUS_KEYS = ("passed", "failed", "pending", "skipped", "other")


def _is_nonneg_int(val: Any) -> TypeGuard[int]:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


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
    counts: dict[str, int] = {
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
        if isinstance(status, str) and status in _STATUS_KEYS:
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

    safe_start = max(0, int(start_ms))
    safe_stop = max(safe_start, int(stop_ms))
    summary: dict[str, Any] = {
        **counts,
        "flaky": flaky_count,
        "suites": len(suites),
        "start": safe_start,
        "stop": safe_stop,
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
    if not isinstance(data.get("specVersion"), str) or not data.get("specVersion"):
        errors.append("specVersion must be a non-empty string.")
    results = data.get("results")
    if not isinstance(results, dict):
        errors.append("results must be an object.")
        return errors

    tool = results.get("tool")
    if not isinstance(tool, dict) or not isinstance(tool.get("name"), str) or not tool["name"]:
        errors.append("results.tool.name must be a non-empty string.")

    tests = results.get("tests")
    summary = results.get("summary")
    if not isinstance(summary, dict):
        errors.append("results.summary must be an object.")
    else:
        counts_ok = True
        for req_key in ("tests", "passed", "failed", "pending", "skipped", "other", "start", "stop"):
            val = summary.get(req_key)
            if not _is_nonneg_int(val):
                errors.append(f"results.summary.{req_key} must be a non-negative integer.")
                if req_key in ("tests", *_STATUS_KEYS):
                    counts_ok = False
        if counts_ok:
            expected_sum = sum(int(summary[k]) for k in _STATUS_KEYS)
            if int(summary["tests"]) != expected_sum:
                errors.append(
                    f"results.summary.tests ({summary['tests']}) must equal sum of status counts ({expected_sum})."
                )
            if isinstance(tests, list) and int(summary["tests"]) != len(tests):
                errors.append(
                    f"results.summary.tests ({summary['tests']}) must equal len(results.tests) ({len(tests)})."
                )
        if _is_nonneg_int(summary.get("start")) and _is_nonneg_int(summary.get("stop")):
            if int(summary["stop"]) < int(summary["start"]):
                errors.append("results.summary.stop must be >= results.summary.start.")

    if not isinstance(tests, list):
        errors.append("results.tests must be a list.")
    else:
        valid_statuses = set(_STATUS_KEYS)
        for idx, t in enumerate(tests):
            if not isinstance(t, dict):
                errors.append(f"results.tests[{idx}] must be an object.")
                continue
            if not isinstance(t.get("name"), str) or not t["name"]:
                errors.append(f"results.tests[{idx}].name must be a non-empty string.")
            if t.get("status") not in valid_statuses:
                errors.append(f"results.tests[{idx}].status invalid: {t.get('status')!r}.")
            dur = t.get("duration")
            if (
                not isinstance(dur, (int, float))
                or isinstance(dur, bool)
                or not math.isfinite(float(dur))
                or float(dur) < 0.0
            ):
                errors.append(f"results.tests[{idx}].duration must be a non-negative finite number.")
    return errors


def merge_ctrf_reports(reports: list[dict[str, Any]], *, deduplicate: bool = False) -> dict[str, Any]:
    if not isinstance(reports, list):
        raise ValueError("reports must be a list of CTRF report objects.")
    if not reports:
        return build_ctrf_report(start_ms=0, stop_ms=0, tests=[])

    merged_tests: list[dict[str, Any]] = []
    seen_index: dict[tuple[str, str], int] = {}
    starts: list[int] = []
    stops: list[int] = []
    tool_name = "pytest"
    tool_version: str | None = None
    merged_env: dict[str, Any] = {}
    merged_extra: dict[str, Any] = {}
    merged_collection_errors: list[Any] = []

    for rep in reports:
        if not isinstance(rep, dict):
            raise ValueError("Each CTRF report in merge must be a JSON object.")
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
            if _is_nonneg_int(st):
                starts.append(int(st))
            sp = summ.get("stop")
            if _is_nonneg_int(sp):
                stops.append(int(sp))
        env = res.get("environment")
        if isinstance(env, dict):
            for k, v in env.items():
                merged_env.setdefault(k, v)
        extra = res.get("extra")
        if isinstance(extra, dict):
            for k, v in extra.items():
                if k == "collectionErrors" and isinstance(v, list):
                    merged_collection_errors.extend(v)
                else:
                    merged_extra.setdefault(k, v)
        tests = res.get("tests", [])
        if isinstance(tests, list):
            for item in tests:
                if not isinstance(item, dict):
                    continue
                if deduplicate:
                    raw_suite = item.get("suite")
                    suite_key = (
                        "/".join(str(x) for x in raw_suite)
                        if isinstance(raw_suite, list)
                        else str(raw_suite or "")
                    )
                    dedup_key = (suite_key, str(item.get("name") or ""))
                    existing_idx = seen_index.get(dedup_key)
                    if existing_idx is not None:
                        merged_tests[existing_idx] = item
                        continue
                    seen_index[dedup_key] = len(merged_tests)
                merged_tests.append(item)

    if merged_collection_errors:
        merged_extra["collectionErrors"] = merged_collection_errors

    pos_starts = [s for s in starts if s > 0]
    effective_start = min(pos_starts) if pos_starts else (min(starts) if starts else 0)
    effective_stop = max(stops) if stops else 0
    if effective_stop < effective_start:
        effective_stop = effective_start

    return build_ctrf_report(
        tool_name=tool_name,
        tool_version=tool_version,
        start_ms=effective_start,
        stop_ms=effective_stop,
        tests=merged_tests,
        environment=merged_env or None,
        extra=merged_extra or None,
    )

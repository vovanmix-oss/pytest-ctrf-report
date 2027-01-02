from __future__ import annotations

import re
from typing import Any

SARIF_SCHEMA_URL = "https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/schemas/sarif-schema-2.1.0.json"
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:/")


def _fnv1a64_hex(data: str) -> str:
    h = 0xCBF29CE484222325
    for b in data.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def _normalize_uri(path: str) -> str:
    uri = path.replace("\\", "/").strip()
    while uri.startswith("./"):
        uri = uri[2:]
    if _WIN_DRIVE_RE.match(uri):
        uri = uri[2:]
    uri = uri.lstrip("/")
    return uri or "tests"


def _parse_positive_line(raw_line: Any) -> int:
    if isinstance(raw_line, int) and not isinstance(raw_line, bool):
        return max(1, raw_line)
    if isinstance(raw_line, float) and raw_line.is_integer():
        return max(1, int(raw_line))
    if isinstance(raw_line, str) and raw_line.strip().lstrip("-").isdigit():
        return max(1, int(raw_line.strip()))
    return 1


def ctrf_to_sarif(ctrf_report: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(ctrf_report, dict):
        raise ValueError("Root CTRF payload must be a JSON object.")
    res = ctrf_report.get("results", {})
    if not isinstance(res, dict):
        raise ValueError("CTRF results must be a JSON object.")
    tool = res.get("tool", {})
    if not isinstance(tool, dict):
        tool = {}
    tests = res.get("tests", [])
    if not isinstance(tests, list):
        raise ValueError("CTRF results.tests must be a JSON array.")
    extra = res.get("extra", {})
    collection_errors = extra.get("collectionErrors", []) if isinstance(extra, dict) else []

    rules_by_id: dict[str, int] = {}
    rules: list[dict[str, Any]] = []
    sarif_results: list[dict[str, Any]] = []

    def ensure_rule(rule_id: str, description: str) -> int:
        if rule_id not in rules_by_id:
            rules_by_id[rule_id] = len(rules)
            rules.append(
                {
                    "id": rule_id,
                    "shortDescription": {"text": description},
                    "defaultConfiguration": {"level": "error"},
                }
            )
        return rules_by_id[rule_id]

    for test in tests:
        if not isinstance(test, dict) or test.get("status") != "failed":
            continue
        suite = test.get("suite") or "pytest"
        suite_str = "::".join(str(s) for s in suite) if isinstance(suite, list) else str(suite)
        rule_id = "pytest/test-failure"
        r_idx = ensure_rule(rule_id, "Pytest test assertion or execution failure")

        msg = str(test.get("message") or test.get("trace") or f"Test failed: {test.get('name')}")
        file_path = _normalize_uri(str(test.get("filePath") or "tests"))
        line = _parse_positive_line(test.get("line"))

        seed = f"{rule_id}:{test.get('name')}:{line}"
        fp = f"{_fnv1a64_hex(seed)}:1"
        sarif_results.append(
            {
                "ruleId": rule_id,
                "ruleIndex": r_idx,
                "level": "error",
                "message": {"text": msg},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": file_path},
                            "region": {"startLine": line},
                        }
                    }
                ],
                "partialFingerprints": {"primaryLocationLineHash": fp},
                "properties": {"suite": suite_str, "testName": str(test.get("name") or "")},
            }
        )

    if isinstance(collection_errors, list):
        for col_err in collection_errors:
            if not isinstance(col_err, dict):
                continue
            rule_id = "pytest/collection-error"
            r_idx = ensure_rule(rule_id, "Pytest test collection SyntaxError or ImportError")
            nodeid = str(col_err.get("nodeid") or "tests")
            file_path = _normalize_uri(nodeid.split("::")[0] or "tests")
            line = _parse_positive_line(col_err.get("line"))
            msg = str(col_err.get("longrepr") or f"Collection failed: {nodeid}")
            fp = f"{_fnv1a64_hex(f'{rule_id}:{nodeid}:{line}')}:1"
            sarif_results.append(
                {
                    "ruleId": rule_id,
                    "ruleIndex": r_idx,
                    "level": "error",
                    "message": {"text": msg},
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": file_path},
                                "region": {"startLine": line},
                            }
                        }
                    ],
                    "partialFingerprints": {"primaryLocationLineHash": fp},
                    "properties": {"nodeid": nodeid},
                }
            )

    return {
        "$schema": SARIF_SCHEMA_URL,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": str(tool.get("name") or "pytest"),
                        "version": str(tool.get("version") or "0.0.0"),
                        "rules": rules,
                    }
                },
                "results": sarif_results,
            }
        ],
    }

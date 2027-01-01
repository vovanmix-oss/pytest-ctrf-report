from __future__ import annotations

from typing import Any

SARIF_SCHEMA_URL = "https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/schemas/sarif-schema-2.1.0.json"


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
    return uri.lstrip("/")


def ctrf_to_sarif(ctrf_report: dict[str, Any]) -> dict[str, Any]:
    res = ctrf_report.get("results", {})
    tool = res.get("tool", {})
    tests = res.get("tests", [])

    rules_by_id: dict[str, int] = {}
    rules: list[dict[str, Any]] = []
    sarif_results: list[dict[str, Any]] = []

    for test in tests:
        if test.get("status") != "failed":
            continue
        suite = test.get("suite") or "pytest"
        if isinstance(suite, list):
            suite_str = "::".join(str(s) for s in suite)
        else:
            suite_str = str(suite)
        rule_id = "pytest/test-failure"
        if rule_id not in rules_by_id:
            rules_by_id[rule_id] = len(rules)
            rules.append(
                {
                    "id": rule_id,
                    "shortDescription": {"text": "Pytest test assertion or execution failure"},
                    "defaultConfiguration": {"level": "error"},
                }
            )

        msg = str(test.get("message") or test.get("trace") or f"Test failed: {test.get('name')}")
        file_path = _normalize_uri(str(test.get("filePath") or "tests"))
        raw_line = test.get("line")
        if isinstance(raw_line, int) and not isinstance(raw_line, bool):
            line = max(1, raw_line)
        elif isinstance(raw_line, str) and raw_line.strip().isdigit():
            line = max(1, int(raw_line.strip()))
        else:
            line = 1

        seed = f"{rule_id}:{test.get('name')}:{line}"
        fp = f"{_fnv1a64_hex(seed)}:1"
        sarif_results.append(
            {
                "ruleId": rule_id,
                "ruleIndex": rules_by_id[rule_id],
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

# pytest-ctrf-report

Zero-dependency `pytest` 8/9+ test reporting plugin and CLI emitting:

1. **Canonical CTRF v0.0.4 JSON** (`--ctrf-report=ctrf-report.json` or `--ctrf-report=-` for `stdout`).
2. **Drop-In `pytest-json-report` v1 JSON** (`--json-report --json-report-file=.report.json` or `--json-report-file=-`), fixing the four breakages in unmaintained `pytest-json-report`:
   - `pytest-metadata` 2.x and 3.x (`StashKey`) compatibility without `AttributeError`.
   - Captures session-level `record_testsuite_property` and test-level `record_property`.
   - Tracks `pytest-rerunfailures` (`outcome == "rerun"`) retry counts and `flaky` status without clobbering retry history.
   - Aggregates cleanly on `pytest-xdist` controller nodes without partial worker overwrites.
3. **OASIS SARIF 2.1.0 Failure & Collection-Error Diagnostics** (`--sarif-report=pytest.sarif`) for GitHub Code Scanning and PR gates, plus **GitHub Actions Step Summaries** (auto-emitted to `$GITHUB_STEP_SUMMARY` whenever a report flag or `--ctrf-github-summary` is active; opt out with `--no-ctrf-github-summary`).

## Installation & Pytest Usage

```bash
pip install pytest-ctrf-report

# Emit CTRF v0.0.4 JSON + OASIS SARIF 2.1.0 + GitHub Step Summary
pytest --ctrf-report=ctrf.json --sarif-report=pytest.sarif --ctrf-github-summary

# Drop-in replacement for pytest-json-report (including stdout piping)
pytest --json-report --json-report-file=.report.json
pytest --json-report --json-report-file=- -q
```

## CLI (`pytest-ctrf-report`)

```bash
# Merge sharded CI matrix CTRF reports (with O(N) suite+name deduplication)
pytest-ctrf-report merge shard-1.json shard-2.json -o merged-ctrf.json --deduplicate --json

# Validate CTRF v0.0.4 schema, summary sum/length parity & non-negative integer invariants
pytest-ctrf-report validate merged-ctrf.json --json

# Convert CTRF failures & collection errors to OASIS SARIF 2.1.0
pytest-ctrf-report to-sarif merged-ctrf.json -o results.sarif --json
```

Exit codes: `0` valid/success, `1` CTRF validation errors, `2` CLI usage, missing file, or malformed JSON error (emits structured JSON error on stdout when `--json` is passed).

## License

MIT

# pytest-ctrf-report

Zero-dependency `pytest` 8/9+ **drop-in `pytest-json-report` v1 migration bridge**, **OASIS SARIF 2.1.0 failure & collection-error emitter**, and **CTRF v1.0.0 JSON reporter & shard-merger CLI**:

1. **Drop-In `pytest-json-report` v1 Replacement** (`--json-report --json-report-file=.report.json` or `--json-report-file=-`), fixing the four `pytest` 8/9 breakages in unmaintained `pytest-json-report` (`1.5.0`, last released March 2022):
   - `pytest-metadata` 2.x and 3.x (`StashKey`) compatibility without `AttributeError`.
   - Captures session-level `record_testsuite_property` and test-level `record_property`.
   - Tracks `pytest-rerunfailures` (`outcome == "rerun"`) retry counts and `flaky` status without clobbering retry history.
   - Aggregates cleanly on `pytest-xdist` controller nodes without partial worker overwrites.
2. **OASIS SARIF 2.1.0 Failure & Collection-Error Diagnostics** (`--sarif-report=pytest.sarif`) for GitHub Code Scanning and PR gates, plus **GitHub Actions Step Summaries** (auto-emitted to `$GITHUB_STEP_SUMMARY` whenever a report flag or `--ctrf-github-summary` is active; opt out with `--no-ctrf-github-summary`).
3. **Canonical CTRF v1.0.0 JSON + Sharded CI Matrix Merger** (`--ctrf-report=ctrf-report.json` or `--ctrf-report=-` for `stdout`, with backward-compatible validation and merging of CTRF `0.0.4` and `1.0.0` shards). Unlike CTRF-only emitters (`pytest-json-ctrf`), `pytest-ctrf-report` ships zero external runtime dependencies beyond `pytest` and unifies legacy `--json-report` consumers, GitHub SARIF 2.1.0 code-scanning annotations, and CTRF `1.0.0` in a single test pass.

## Installation & Pytest Usage

```bash
pip install pytest-ctrf-report

# Drop-in replacement for pytest-json-report + SARIF 2.1.0 + CTRF v1.0.0 in a single run
pytest --json-report --json-report-file=.report.json --ctrf-report=ctrf.json --sarif-report=pytest.sarif

# Stream JSON v1 or CTRF v1.0.0 cleanly to stdout
pytest --json-report --json-report-file=- -q
```

## CLI (`pytest-ctrf-report`)

```bash
# Merge sharded CI matrix CTRF reports (with O(N) suite+name deduplication) into CTRF v1.0.0
pytest-ctrf-report merge shard-1.json shard-2.json -o merged-ctrf.json --deduplicate --json

# Validate CTRF (v1.0.0 & v0.0.4) schema, summary sum/length parity & non-negative integer invariants
pytest-ctrf-report validate merged-ctrf.json --json

# Convert CTRF failures & collection errors to OASIS SARIF 2.1.0
pytest-ctrf-report to-sarif merged-ctrf.json -o results.sarif --json
```

Exit codes: `0` valid/success, `1` CTRF validation errors, `2` CLI usage, missing file, or malformed JSON error (emits structured JSON error on stdout when `--json` is passed).

## License

MIT

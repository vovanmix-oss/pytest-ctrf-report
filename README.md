# pytest-ctrf-report

Zero-dependency `pytest` 8/9+ test reporting plugin and CLI merger emitting:

1. **Canonical CTRF v0.0.4 JSON** (`--ctrf-report=ctrf-report.json` or `--ctrf-report=-` for `stdout`).
2. **100% Drop-In `pytest-json-report` v1 JSON** (`--json-report --json-report-file=.report.json` or `--json-report-file=-`), fixing the four major breakages in unmaintained `pytest-json-report`:
   - `pytest-metadata` 2.x and 3.x (`StashKey`) compatibility without `AttributeError`.
   - Captures session-level `record_testsuite_property` and test-level `record_property`.
   - Tracks `pytest-rerunfailures` (`outcome == "rerun"`) retry counts and flaky status instead of overwriting phases.
   - Streams clean JSON directly to `stdout` when path is `-`, and aggregates cleanly on `pytest-xdist` controller nodes.
3. **OASIS SARIF 2.1.0 Failure Report** (`--sarif-report=pytest.sarif`) for GitHub Code Scanning and CI gates.

## Installation

```bash
pip install pytest-ctrf-report
```

## Usage

```bash
# Emit CTRF v0.0.4 JSON
pytest --ctrf-report=ctrf-report.json

# Drop-in replacement for pytest-json-report (including stdout piping)
pytest --json-report --json-report-file=.report.json
pytest --json-report --json-report-file=- -q

# Emit OASIS SARIF 2.1.0 alongside CTRF
pytest --ctrf-report=ctrf.json --sarif-report=results.sarif

# Merge sharded CTRF reports across CI matrix containers
pytest-ctrf-report merge shard-1.json shard-2.json -o merged-ctrf.json
```

## License

MIT

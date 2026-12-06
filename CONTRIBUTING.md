# Contributing

Keep changes small, reviewable, and backed by fixtures or test systems. Broad
endpoint coverage is not a goal on its own.

## Development setup

The development toolchain requires Python 3.14.2 or newer.

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
python -m pip install -e ".[test]"
ruff format --check .
ruff check .
mypy
pytest
```

CI runs each full suite in four parts side by side: `pytest --shard 2/4` runs
the second part. The parts are balanced by the run times in
`tests/shard_durations.json`; after larger changes to the tests,
`pytest --shard-store-durations` writes them again from a full run.

For the appliance dialog's browser tests:

```bash
npm ci
npx playwright install --with-deps chromium
npm test
```

The property-based and stateful tests use Hypothesis. A normal `pytest` run
uses the profile `ci`: few examples in a fixed order, so the result is the
same on every run. For a long random run, choose the profile `chaos`; it keeps
failing examples in `~/.cache/bosch-hypothesis-db` and tries them first on the
next run:

```bash
BBH_HYPOTHESIS_PROFILE=chaos pytest -m chaos -p no:cacheprovider --timeout 3600 --no-cov
```

The timeout applies to each test. `BBH_CHAOS_EXAMPLES` limits the examples of
the stateful runs (each file names its default, up to 1,000). The runs on the
simulated iCom gateway take real time: an example of
`tests/test_chaos_icom_local.py` takes about 16 seconds, so about 60 fit into
the hour, while its default of 300 does not:

```bash
BBH_HYPOTHESIS_PROFILE=chaos BBH_CHAOS_EXAMPLES=60 pytest -m chaos -p no:cacheprovider --timeout 3600 --no-cov
```

The run over the coordinator of a cloud plant
(`tests/test_chaos_coordinator.py`) takes about 15 seconds per example alone
and longer next to the other chaos tests; its default of 60 fits into the
hour. When the
timeout ends a stateful run, the test fails with the timeout alone: the
machine stops at its next step and leaves no task behind.

During a stateful run and during each example over random answers, pytest's
log capture takes no record, so a long run does not grow by gigabytes; when a
run fails, its report shows the last 2,000 log records (of the last failing
example).

## Before opening a pull request

1. Open or reference an issue for user-visible behavior.
2. Keep one risk class per pull request: authentication, device support,
   writing, energy semantics, or architecture/migration.
3. Add tests for success, missing data, malformed data, and relevant HTTP
   failures.
4. Add German and English user-facing text.
5. Update documentation and the changelog when users are affected.
6. Run `ruff format --check .`, `ruff check .`, `mypy`, and `pytest`.

All changes to `main` go through a pull request. Required checks must pass and
all review conversations must be resolved before squash-merging.

## Definition of done

A capability must have documented semantics, dynamic presence checks, strict
known-field validation, stable identity, correct Home Assistant metadata,
redacted diagnostics, a measured cloud-load impact, and fixture-backed tests.
Writable capabilities additionally require value validation and read-back.

## Real-device fixtures

Only anonymized structural fixtures belong in Git. Follow
[the privacy and fixture policy](docs/privacy-and-fixtures.md). If uncertain,
do not upload the data; contact the maintainer privately first.

## Source and license provenance

This project is an independent implementation. A pull request that adapts code
from another project must identify the source, exact scope, commit, and license
and preserve every required notice. Do not submit proprietary application
files, certificates, logos, secrets, or code taken from other vendors' software.

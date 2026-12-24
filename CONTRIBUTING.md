# Contributing

## Development setup

Use a fresh Python environment at the repository root.

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pre_commit install
```

## Local validation

```bash
python3 -m pre_commit run --all-files
python3 -I scripts/check_release.py --check-lean
python3 -I -m mypy
python3 -m pytest -q templates client_harness_template/tests service/tests examples/snappyhexmesh_campaign/tests
python3 scripts/check_internal_links.py --tracked
python3 scripts/release_smoke.py
```

Mypy reads its [scope and settings](pyproject.toml) from the repository root.
See [type safety](docs/type-safety.md) for the lean environment and typing policy.
The [CI workflow](.github/workflows/ci.yml) lists the documentation, numerical,
case-study and packaging checks. CI runs lean unit tests on Python 3.11 and 3.12.

For AWS adapter development, install `.[aws]` in a separate environment to
exercise the boto3 tests with mocked clients. To test the ordinary optional GP
backend in a numerical environment, run
`RUN_GP_TESTS=1 python3 -m pytest -q templates/bo_client/tests/test_suggest.py::test_suggest_works_with_gp_backend`.

## Maintainer smoke and reference artifacts

The release smoke test runs mutating commands in temporary campaign copies.
For a manual loop use the [portable quickstart](quickstart/README.md).
To replace the golden acquisition log deliberately, follow its
[regeneration procedure](docs/examples/decision_trace/README.md).
See the [release guide](docs/release-guide.md) for exact-source checks and publication.

## Pull requests

Describe the behavior change, include regression coverage, and update the relevant
contract or command documentation. Keep machine-specific paths and private material
out of tracked files.

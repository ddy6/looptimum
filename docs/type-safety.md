# Type safety

## Checker and gate scope

The [mypy configuration](../pyproject.toml) defines the checked runtime, service,
harness and tooling modules, strictness flags and per-module exceptions. CI uses
Python 3.12 with [development dependencies](../requirements-dev.txt).

```bash
python3 -I scripts/check_release.py --check-lean
python3 -I -m mypy
```

Use the same interpreter for both commands. The first detects optional numerical
packages that could hide missing-import errors. Isolated mode excludes user-site
packages and inherited Python path overrides.

## Boundary types and suppressions

Use explicit record or protocol types for stable interfaces. Keep `Any` at
JSON, file I/O and weakly typed external-library boundaries. Document the reason
and a tightening target for other uses. Scope suppressions to a module or error
code and include a removal target. See [contributor checks](../CONTRIBUTING.md).

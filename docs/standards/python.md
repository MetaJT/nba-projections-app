# Python Standards

- **Linting and formatting:** Ruff
- **Type checking:** mypy
- **Tests:** pytest
- Type hints are required on every function.

## Approved packages

Starting list: nba_api, pytest, Ruff, mypy.

Approved by Jordan on 2026-11-28 (docs/design/nba-projection-bot.md, section 5):

- requests (runtime): HTTP for the Discord webhook and the status provider.
- pytest-cov (dev): coverage measurement and the 80% CI gate.
- types-requests (dev): type stubs so mypy strict can check code that uses requests.
- setuptools (build): build backend in pyproject.toml so `pip install -e .` works.
- pyyaml (dev): parses the GitHub workflow files in tests, in place of hand-written YAML
  parsing and regex text checks.
- types-PyYAML (dev): type stubs so mypy strict can check tests that use pyyaml.

The architect proposes the rest in the technical design, for Jordan's sign-off. Once
approved, they are added here.

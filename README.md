# nba-projections-app
A private Discord bot that posts statistical projections for NBA players.

## Local development

Use Python 3.12 in a virtual environment.

```
pip install -e ".[dev]"
ruff check .
ruff format --check .
mypy
pytest
```

## Probe

`probe` calls every data provider against the real sources and prints one line per
provider (row count and field names). It never opens the store. It also lists the
`position` texts it sees for the current season and for the oldest backfill season.

```
python -m nba_bot probe --save-dir <dir>
```

`--save-dir` also writes each raw response as JSON under `<dir>`. To check the sources from
GitHub's runners, use the Probe workflow: open the Actions tab and choose Run workflow.
GitHub runs `workflow_dispatch` workflows only from the default branch, so this works once
`probe.yml` is on `main`.

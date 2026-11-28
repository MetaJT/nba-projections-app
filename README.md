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

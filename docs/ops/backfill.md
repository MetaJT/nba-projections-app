# Backfill (one time)

## What it does

The backfill fetches three past seasons of league-wide game logs plus player positions and
stores them in the database on the `bot-data` branch. It runs once. A rerun skips seasons
already stored, and `force` refetches every season. The first run also creates the
`bot-data` branch.

## Run it from Actions

1. Open the Actions tab, pick "Backfill", press "Run workflow" on `main`.
2. Or from a terminal: `gh workflow run backfill.yml --ref main`.

`workflow_dispatch` only works once `backfill.yml` is on `main`, so run it after the
feature is merged. Tick `force` only to refetch every season.

## Read the result

Open the backfill step's log and find the line starting `backfill:`. The
`players_without_position` count near 0 means the position source covers past seasons
(design 7.3 item 3 (d)). A high count means many players have no position.

## If stats.nba.com blocks GitHub's runners

If the run fails with timeouts or connection errors, run these four commands, in order,
from your own clone of `main`, from the repository root, after `pip install -e .` in a
Python 3.12 environment:

```
python -m nba_bot state pull
python -m nba_bot ingest
python -m nba_bot backfill
python -m nba_bot state push --message "backfill"
```

## After a failure

- After a failed `ingest` or `backfill`, still run
  `python -m nba_bot state push --message "backfill"`. It keeps the seasons that
  succeeded, and a rerun fetches only what failed.
- After a failed `state pull`, stop and run nothing else. There is no database to push
  (R27, R30).

## Collisions and the ruleset

- A local run can collide with a scheduled run. `state push` then fails its
  force-with-lease check, nothing is lost, and you run the four commands again.
- The `main` ruleset must not cover `bot-data` (it targets `main` only), or `state push`
  cannot force-push it.

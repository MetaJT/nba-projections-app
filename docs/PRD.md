# NBA Projection Bot — PRD (v1)

## Overview

A private Discord bot that posts game-day performance projections for a small set of NBA players, then posts a next-day evaluation comparing projections to actual results. Built using the AI software factory approach (PRD → automated build → CI/CD with guardrails).

## Goals

- Deliver a projection for points, rebounds, and assists for each tracked player one hour before tip-off.
- Post a next-day eval of projected vs. actual stats.
- Hit the initial accuracy targets (below), then improve over time.
- Run at zero cost for the MVP.

## Non-Goals (MVP)

- Public or monetized release; auth, scaling, or multi-server support.
- Machine learning models (planned for later).
- Stats beyond points, rebounds, and assists.
- Paid data sources.

## Users

Jordan and his friends, in one private Discord server.

## Scope

**League:** NBA

**Tracked players (6):** Luka Dončić (LAL), Victor Wembanyama (SAS), Jayson Tatum (BOS), Giannis Antetokounmpo (MIA), Shai Gilgeous-Alexander (OKC), Nikola Jokić (DEN).

**Stats projected:** Points, rebounds, assists.

**Data:** Ingest league-wide game logs, team stats, and player positions for context (opponent defense, pace), but publish projections only for tracked players. Game logs cover the current season plus the three past seasons, loaded once as a backfill.

## Functional Requirements

1. **Schedule detection:** Check the NBA schedule daily and find games involving tracked players.
2. **Pre-game projection:** About 60 minutes before each tip-off, compute and post projections to a designated Discord channel.
3. **Player status handling:** If a player is listed as out, post that instead of a projection. If questionable, post the projection with a flag.
4. **Next-day eval:** Each morning, post a recap for the previous day's games: projected vs. actual, the miss for each stat, and running season averages of the error. The eval also reports the benchmark model's error next to the posted model's, and splits the error between games where a key teammate sat and games where all of them played.
5. **Persistence:** Store game logs, projections, and results for evaluation and future modeling.

## Projection Method (v1)

The method is defined in [docs/projection-spec.md](projection-spec.md), which is the source of truth for how projections are computed. In short:

- A projection is expected minutes times per-minute rates, scaled for the opponent and for pace.
- Minutes account for back-to-backs, injury returns, and blowout risk.
- Points are built from shot attempts and shooting percentages, not from a points rate.
- The opponent adjustment uses what a team allows overall and to the player's position.
- Which key teammates played is recorded for each projection. The adjustment for it comes in v1.2.
- The simple weighted-average model stays as a benchmark. It is stored and evaluated but not posted.
- The full model goes live on the spec's starting values. Backtesting is built alongside launch and tunes them afterward.
- Keep the method modular so an ML model can replace it later and be compared against it.

## Success Metrics

Mean absolute error per player-game, tracked over a rolling window:

- Points: 4 to 6
- Rebounds: about 2
- Assists: about 2

Targets can be adjusted as baseline data comes in.

## Technical Approach

- **Language:** Python
- **Data source:** nba_api (free, unofficial NBA stats). Put it behind a data-provider interface so a paid API can be swapped in later.
- **Hosting/scheduling:** GitHub Actions cron, running about every 30 minutes, to check for tip-offs within the posting window. Also a daily morning job for evals.
- **Storage:** SQLite to start, or free hosted Postgres (Neon/Supabase) if persistence in Actions becomes awkward.
- **Delivery:** Discord webhook, or a bot token, posting to one channel.
- **Secrets:** Discord credentials stored in GitHub Actions secrets.

## Message Format (draft)

**Pre-game:** Player, matchup, tip-off time, projected PTS / REB / AST, and any status flag.

**Eval:** Player, projected vs. actual for each stat, the miss for each stat, and the season-to-date average error.

## Risks & Mitigations

- **nba_api rate limits or blocking from cloud IPs:** cache aggressively, add retries and backoff, and have a fallback provider in mind.
- **Cron timing drift on GitHub Actions:** use a posting window (e.g., 45 to 75 minutes before tip-off) and keep each post from being sent twice.
- **Late injury news:** re-check status before posting and show flags clearly.

## Roadmap

1. **v1 (MVP):** 6 players, PTS/REB/AST from the full method in the projection spec, pre-game posts plus next-day evals. Teammate availability is recorded. Launches on starting values, then tuned by backtesting.
2. **v1.1:** Add threes made, steals, blocks, and combos (PTS+REB+AST).
3. **v1.2:** The teammate adjustment (teammate absences affecting usage), built from the data v1 records.
4. **v2:** ML model trained on stored history, A/B tested against the full method in evals.
5. **v2.1:** Move to a paid data API with official injury feeds.
6. **Later:** Expand the player list, slash commands (e.g., on-demand projection for any player), other sports.

# Projection Method Spec

A projection is expected minutes times per-minute rates, scaled for the opponent and the
pace of the game. This spec is the source of truth for how projections are computed. It
applies to points, rebounds, and assists for the six tracked players.

## How a Projection Is Computed

Each projection is built in this order, for one player in one game.

1. **Project his minutes**, including back-to-backs, injury returns, and blowout risk.
2. **Compute his per-minute rates** for rebounds, assists, and each kind of shot attempt, blended across three windows.
3. **Scale the rates for the opponent**, using what that team allows overall and to his position.
4. **Scale the volume for pace**, using the expected number of possessions in this game.
5. **Multiply through**: minutes times adjusted rates gives rebounds, assists, and shot attempts. Shot attempts times shooting percentages gives points.
6. **Record the context**: the projected minutes, each adjustment that was applied, and which key teammates played.

Every adjustment is kept small and capped. The numbers in this spec are starting values, and backtesting on past games sets the final ones.

## Minutes

Minutes are projected first, because most large misses come from playing time and not from skill.

1. **Baseline.** A weighted average of his minutes over the last 5 games, the last 15, and the season, with the last 5 counting most.
2. **Clean the inputs.** Before averaging:
    - Scale an overtime game back to regulation length.
    - Give half weight to games he left early and to blowouts, since neither shows his normal workload.
3. **Back-to-back.** Trim his minutes on the second night of a back-to-back.
4. **Injury return.** In his first game back after missing several games, trim the baseline. In the next games, step up from what he played last game toward the baseline.
5. **Blowout risk.** Estimate the expected margin from the gap between the two teams' net ratings, plus home court. Below a 10-point margin, change nothing. Above it, trim his minutes on a sliding scale, capped at about 3 minutes. This applies in both directions, since stars also sit when their own team is being blown out.

The projected minutes are stored with the projection, so the eval can tell a minutes miss from a rate miss.

## Per-Minute Rates

Each rate is the total of a stat divided by total minutes over a window, so one short night doesn't skew it. Three windows are blended: the last 5 games, the last 15, and the season.

### Rebounds and assists

- The blend leans on the season, because hot and cold streaks mostly fade.
- Early in the season, last season's rate is mixed in and phased out over his first 20 games.

### Points, from shot volume

Points are built from attempts and percentages, because how often a player shoots is steadier than how often he makes them.

1. **Volume.** Project his two-point attempts, three-point attempts, and free throw attempts per minute, using the same three windows. Volume is steady, so recent games count a little more here than they do for rebounds and assists.
2. **Percentages.** Project his two-point, three-point, and free throw percentages from this season and the three before it, with older seasons counting less. Recent games get no extra weight, because five games of shooting is mostly luck. That is most true for threes. Free throw percentage is close to a fixed number for each player.
3. **Combine.** Points = twos made x 2 + threes made x 3 + free throws made.

All of this comes from box scores, so it needs no new data source.

## Opponent Adjustment

Each piece of the projection gets its own factor: what this opponent allows, divided by the league average. Everything is measured per possession, so pace is handled separately and never counted twice.

| Piece | Opponent measure |
| --- | --- |
| Three-point attempts | Three-point attempts allowed |
| Two-point percentage | Two-point percentage allowed |
| Free throw attempts | How often the opponent fouls |
| Rebounds | Misses available, and how well the opponent rebounds |
| Assists | Assists allowed |

**Dampening.** Defensive numbers are noisy, so only half of each factor is applied, and no factor moves a piece by more than 15%. Early in the season, opponent numbers are pulled toward the league average.

**Defense by position.** For each team, every opposing player's stat line is grouped by position (guard, forward, center) from the league-wide game logs, to get what that team allows to each position. Those samples are smaller, so the position number and the overall team number are blended evenly to start. The blend also covers players whose position is fuzzy, such as Jokić.

## Pace

Pace is the number of possessions a team plays per game. More possessions lift every volume stat.

1. **Expected game pace** = his team's pace + the opponent's pace - the league average. Two fast teams together play faster than either does alone.
2. **Pace factor** = expected game pace divided by his own team's pace. His per-minute rates were already earned at his team's pace, so dividing by it avoids counting pace twice.
3. **Where it applies.** The factor scales shot attempts, rebounds, and assists. Shooting percentages are not touched.
4. **Stability.** Each team's pace is a blend of its season pace and its last 10 to 15 games.

The effect is small, usually a few percent either way.

## Teammates

Version one records teammate availability and does not adjust for it. The adjustment comes in version 1.2, once the data shows how much it matters.

- **Key teammates** are the top two or three players on his team by usage and minutes.
- For every projection, the eval records which key teammates played in that game. This comes from the game logs after the game.
- The eval reports the error separately for games where a key teammate sat, next to games where all of them played.

The adjustment is left out for now because it needs to know before tip-off who is sitting, and free injury sources are the least reliable part of the setup.

## Starting Values

These are starting guesses, not tuned values. They live in `config/bot.toml`, and backtesting sets the final ones. Changing any of them bumps the model version.

| Piece | Setting | Starting value |
| --- | --- | --- |
| Minutes | Window weights (last 5 / last 15 / season) | 50% / 30% / 20% |
| Minutes | Overtime game | Scaled to 48 minutes of game time |
| Minutes | Early exit or blowout game in the window | Half weight |
| Minutes | A game counts as a blowout | Final margin of 20 or more |
| Minutes | A game counts as an early exit | Under 60% of his usual minutes |
| Minutes | Back-to-back, second night | Minutes x 0.96 |
| Minutes | Injury return applies after | 3 or more games missed in a row |
| Minutes | First game back | Baseline x 0.85 |
| Minutes | Next two games back | Halfway from last game's minutes to the baseline |
| Blowout risk | Home court | 2 points |
| Blowout risk | No change below | 10-point expected margin |
| Blowout risk | Trim above that | 0.3 minutes per point, capped at 3 minutes |
| Rates | Rebounds and assists (last 5 / last 15 / season) | 25% / 35% / 40% |
| Rates | Shot attempts (last 5 / last 15 / season) | 35% / 35% / 30% |
| Rates | Last season mixed in | Phased out over his first 20 games |
| Percentages | Two-point and three-point | This season and the three before it, weighted by attempts, with older seasons counting less |
| Percentages | Free throw | All stored seasons, weighted by attempts |
| Opponent | Share of each factor applied | 50% |
| Opponent | Largest change from one factor | 15% |
| Opponent | Position number / team number | 50% / 50% |
| Pace | Recent window for team pace | Last 15 games |
| Teammates | Key teammates tracked per player | Top 3 by usage and minutes |

## Benchmark and Backtesting

More detail is not automatically more accurate, so every piece has to prove it lowers the error.

- **Benchmark.** The simple model from the current design (weighted rates times minutes, with one pace factor and one defense factor) keeps running under its own model name. Only the full model's projections are posted. The eval reports the error of both.
- **Backtesting.** The full model goes live on the starting values, and the backtest is built alongside it. The backtest runs the model on past games from the three past seasons and the current one, using only data that was available before each game. Once it exists, it tunes the starting values above and the tuned values are swapped in, and a change to the model is rejected if it makes the error worse.
- **Per-piece check.** The backtest reports the error with each piece switched off in turn (blowout risk, shot volume, position defense, pace), so a piece that doesn't help can be removed.
- **Targets** stay as in the PRD: an average miss of 4 to 6 points, about 2 rebounds, and about 2 assists.

## Data This Method Needs

The storage built in feature 2 already covers most of this method. Two things are missing from what feature 3 ingests, and the architect needs to plan them before the projection feature.

| Need | In the current design? |
| --- | --- |
| Shot attempts and makes, rebounds, assists, and minutes for every player in every game | Yes, in `player_game_logs` |
| Projected minutes stored with each projection | Yes, `expected_minutes` |
| Every rate and adjustment that was applied | Yes, `details_json` |
| Two models stored for the same game | Yes, projections are keyed by model name |
| Overtime, blowouts, and missed games | Can be worked out from the game logs |
| Which key teammates played | Can be worked out from the game logs at eval time |
| Team net rating, for blowout risk | Not stored, but can be worked out from the game logs |
| Opponent measures for each piece (threes allowed, two-point percentage allowed, fouls, rebounding) | Not stored. `team_stats` holds only pace, defensive rating, and points, rebounds, and assists allowed. Can be worked out from the game logs, or added as columns |
| Player positions | **Missing.** The `players` table has no position, and feature 3 does not fetch one |
| Game logs for the three past seasons | **Missing.** Feature 3 ingests the current season only |

The parts of the technical design that change are the projection formula and its inputs (section 4.5), the data providers (section 4.3), the tables (section 3.2), and the plan for the projection feature. The pace formula also changes: the design averages the two teams' paces, and this spec adds them and subtracts the league average.

## Weekly Review Post

One short post each week turns the nightly evals into a to-do list. It is built with the eval feature. One game is mostly noise, so the model is changed on weekly patterns and not on single nights.

This post is not yet in the technical design. The architect adds it before the next-day-eval feature is cut into tickets.

1. **Accuracy.** The average miss for points, rebounds, and assists, against the targets and against last week.
2. **Against the benchmark.** Whether the full model beat the simple one, and by how much.
3. **Per player.** Each player's average miss, and whether the bot ran high or low on him.
4. **Where the misses came from.** How much was minutes and how much was rates, and how the bot did on back-to-backs, in blowouts, and on nights a key teammate sat.
5. **Biggest miss of the week**, with the reason, and any change worth backtesting.

## Future Improvements

These are not in version 1. Each one is added only if the backtest shows it lowers the error.

### Measured luck

Luck is measured, not set by hand. A dial adjusted after each night ends up chasing noise.

- **The measure.** For each game, compare what he scored with what his shot volume and his normal shooting percentages predicted. That gap is the luck.
- **How it is used.** A hot streak built on shooting far above his norm is trusted less. A hot streak built on more shots is trusted more. In the model, luck becomes how hard recent results are pulled back toward his baseline.
- **How it is set.** Backtesting sets that number.

### More factors to test

| Factor | What it would capture |
| --- | --- |
| Rest, travel, and home or away | Days of rest beyond the back-to-back trim, long road trips, and home court |
| Role changes | A trade or a lineup shift that changes his usage, so older games count for less |
| Opponent injuries | A missing defender, such as a rim protector, that the team's season numbers don't show |
| Late-season situations | Stars being rested, and teams that are tanking |
| A range for each projection | A floor and a ceiling next to the single number |

## Decisions

Decided by Jordan on 2026-12-02:

- **History:** the bot ingests the three past seasons plus the current one. The backfill runs once, and it can be run from Jordan's machine if the NBA API blocks cloud servers.
- **Use of older seasons:** they mainly feed the shooting percentages and the backtest. The per-minute rates still lean on the current season.
- **Launch order:** post first and tune after. The full model goes live on the starting values, the backtest is built alongside, and the benchmark in the eval shows early if the starting values are off.

## Open Questions for the Architect

Both are the architect's call, for Jordan to approve at sign-off.

- **Where do player positions come from?** Confirm a free source, and decide how to treat players listed at two positions.
- **Are opponent measures computed from game logs or stored as new columns?** Either works.

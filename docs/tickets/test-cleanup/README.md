# Feature: test-cleanup (tests that cannot fail, unlabeled hand-edited fixtures)

**Branch:** `feature/test-cleanup` (cut from `main` at eb493c0, after feature 3 merged via
PR #28)
**Design:** none. This is a standalone cleanup feature cut from docs/factory/warnings.md for
the rules Jordan approved on 2026-12-02: docs/standards/testing.md "Every test must be able
to fail" and "Saved sample data", and the two matching blocking items in
docs/standards/review-checklist.md. The rules apply from the next ticket on, so the existing
tests and fixtures that break them are fixed here, before the projection feature.

Tickets are built one at a time in this order. Each ticket is one pull request from its own
branch, cut from `feature/test-cleanup`, back into `feature/test-cleanup`.

**No product code changes in this feature.** Every ticket touches only test files or
fixture notes. No file under `nba_bot/`, `config/` or `.github/` changes. If a rewritten
test fails against the unchanged product code, the owner stops and reports it, and the
ticket comes back to the TPM; the product fix becomes its own ticket.

**Fail check.** testing.md requires whoever writes a test to show it fails when the behavior
it checks is broken. Each criterion that rewrites a test names the temporary break to use.
The owner makes the break, sees the test go red, restores the code, and reports the red
output (builder in the pull request, validator in its report). Breaks are never committed.

**Who owns which file** (testing.md "Who writes what"): `tests/unit/` and the fixtures are
builder-owned; `tests/functional/`, `tests/integration/` and `tests/e2e/` are
validator-owned. Each ticket lists its files under both owners. The builder does not edit
validator files, and the validator does not edit builder files; `ci` on a pull request is
judged after the validator's push.

| Order | Ticket | Summary | Builder files | Validator files | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | [01-label-hand-edited-fixtures](01-label-hand-edited-fixtures.md) | Label every hand-edited value in `schedule_league_v2.json` and the two ESPN fixtures in the fixture's `meta.note` (what was changed, captured value, why); no value changes | 3 fixtures | none | None | merged (PR #30) |
| 2 | [02-domain-and-store-schema-tests](02-domain-and-store-schema-tests.md) | Domain sample-value helpers dispatch on type objects; exact `get_type_hints` checks for the core/06 and core/07 `Store` methods; real index and migration-1 checks; dead `if False` branch and import-guard test removed; repo-anchored storage glob; `FrozenInstanceError` | `test_domain.py`, `test_sqlite_store_projections.py` | 4 functional files | 01 (order) | todo |
| 3 | [03-store-posts-results-errors-tests](03-store-posts-results-errors-tests.md) | Exact posts column and index checks; a real no-delete check; non-final game test uses `SCHEDULED`; duplicate "no new migration" test removed; criterion 21 check that can fail (`strip`, `ast`); criterion 9, 12, 13 leftovers | none | 3 functional files | 02 (order) | todo |
| 4 | [04-provider-tests](04-provider-tests.md) | Always-skipping `find_packages` test removed (static mirror covers it); unit `packages.find` test compares dirs to `include`; strict `season_type` AST check; fail check on the ESPN no-`injuries` test | `test_provider_protocols.py` | 2 functional files (+1 fail check only) | 03 (order) | todo |
| 5 | [05-cli-and-ingest-tests](05-cli-and-ingest-tests.md) | Probe save-dir test without `or True` or skipped files; ingest criterion 18 reads team stats back for the computed season; player equality; test-helper and unused-import tests removed | `test_cli_probe.py`, `test_ingest.py` | 2 functional files | 04 (order) | todo |
| 6 | [06-ship-attacker-tests](06-ship-attacker-tests.md) | No permanent NUL skip; garbage `pr view` output written raw; token and body leak checks that can fail; empty-PR-number test (cannot fail, duplicate) removed | none | `test_ship_attacker_criteria.py` | 05 (order) | todo |

The order is by area, not by code dependency: no two tickets touch the same file. Ticket 01
goes first so that the fixture notes are in place before any later ticket's fail checks load
those fixtures.

**Signed off by Jordan on 2026-12-02** (all six tickets; no design step for this cleanup
feature).

## Validator-only tickets (03 and 06)

**Decided by Jordan, 2026-12-02:** the builder cuts the ticket branch from
`feature/test-cleanup`, the validator commits its test changes to that branch, and the
builder then opens the pull request into `feature/test-cleanup`. The rest of the line
(CI, reviewer, merge) runs as usual.

Original note from the TPM:

Tickets 03 and 06 change only validator-owned files, so the builder has nothing to write.
CLAUDE.md step 3a has the builder open the pull request. The TPM does not decide how the line
runs a ticket with no builder work; the orchestrator should settle it with Jordan before
ticket 03 starts (for example: the builder cuts the ticket branch and opens the pull request
after the validator's commit, or the validator opens it).

## Warnings rows

Cut into tickets and removed from docs/factory/warnings.md: core/03 sample-value helpers
(02); core/06 substring annotation checks, index test and migration-1 test, with the core/07
repeat (02); core/08 dead branch and unused-import guard, with the data-providers/06
`test_copy_helper_unused` repeat (02 and 05); core/08 relative glob and
`pytest.raises(Exception)` (02); core/09 posts tests (03); core/10 non-final game and "no new
migration" tests (03); data-providers/01 criterion 21 check (03); data-providers/01
criterion 9, 12, 13 leftovers (03); data-providers/02 always-skipping `find_packages` test
(04); data-providers/02 unit `packages.find` test (04); data-providers/04 `season_type` AST
check (04); data-providers/05 early-return test, already replaced in round 2 (04);
data-providers/05 ESPN team labels, resolved in round 2 (01); data-providers/06 `or True`
(05); data-providers/07 criterion 18 test (05); data-providers/07 player truthiness and
`test_fixed_clock_type` (05); data-providers/08 attacker tests (06).

Kept in shortened form, because the value still needs confirming against the live source,
which no ticket can do (tests never call the real NBA API or ESPN): data-providers/03
postponed game `0022600327`, and data-providers/05 `Questionable`/`Doubtful`/`Probable`
texts. Each closes when Jordan runs the probe command and the real values are seen.

Left open on purpose (not tests that cannot fail, or not tests at all): product-code
robustness, `ship.yml`, design gaps and duplication rows, plus these test rows that are
brittle or incomplete but can fail: core/01 duplicated constants and dev-dependency lists,
core/02 duplicated `otelcol-contrib validate` check, core/03 missing field-type check,
core/06 and data-providers/08 cross-role test edits, core/07 exact public-member counts,
core/10 criterion 11 `eval` of the design block, core/11 "exactly once" launcher check,
data-providers/03 placeholder coverage and positional column indexing, data-providers/05
xfail standard gap, and data-providers/08 shared stub-runner helper.

## Not in any warnings row (for the orchestrator and Jordan)

These break the new "a test does not skip in CI" rule but are not listed in
docs/factory/warnings.md, so this feature does not cover them. The TPM can cut a ticket if
the reviewer logs them or Jordan asks:

- `tests/functional/test_telemetry_criteria.py:211` and `:216`: two `@pytest.mark.skip`
  tests for the MANUAL telemetry criteria 8 and 9 (always skip).
- `tests/functional/test_telemetry_criteria.py:292` and
  `tests/functional/test_cleanup_ci_and_ops_criteria.py:123`: `otelcol-contrib` checks that
  skip when the binary is absent, which it is in CI.

## Manual steps for Jordan

| When | What |
| --- | --- |
| Now | Sign off on tickets 01 to 06 |
| Before ticket 03 starts | Decide with the orchestrator how a validator-only ticket (03, 06) is opened (see above) |
| Any time (your call) | Run `python -m nba_bot probe --save-dir <dir>` (or `probe.yml` on `main`) when a game is postponed and when ESPN lists a `Questionable`, `Doubtful` or `Probable` player, to confirm the two hand-edited fixture values still in warnings.md |

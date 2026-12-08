# Factory Log

One entry per ticket, added by the orchestrator when the ticket closes.

| Ticket | Feature | Passed first time | Rounds | Escalated | Where Jordan stepped in |
| --- | --- | --- | --- | --- | --- |
| scaffold/01-package-and-tooling | scaffold | no | 1 (reviewer sent tests back to validator) | no | None (Jordan pre-approved ticket merges into the feature branch) |
| scaffold/02-ci-workflow | scaffold | yes | 0 | no | None (Jordan pre-approved ticket merges into the feature branch) |
| scaffold/03-ship-workflow-and-github-settings | scaffold | yes | 0 | no | None (Jordan pre-approved ticket merges into the feature branch) |
| scaffold/04-telemetry-local-collector | scaffold | no | 1 (manual criterion 8 failed: project settings env not applied; design revised to launcher) | no | Asked for the manual checks to be run for him; approved PyYAML |
| core/01-cleanup-test-tooling | core | no | 1 (reviewer sent validator test back: missing type hints in plugin string) | no | None (Jordan pre-approved ticket merges) |
| core/02-cleanup-ci-and-ops | core | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| core/03-domain-clock-seasons | core | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| core/05-store-migrations-and-reference-data | core | no | 1 (reviewer sent code back: per-call writes not one transaction) | no | None (Jordan pre-approved ticket merges) |
| core/06-store-games-and-game-logs | core | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| core/04-config-loader | core | yes | 0 | no | Signed off on the amended ticket (R8 criteria) before it started |
| core/07-store-window-b2b-team-stats | core | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| core/08-store-statuses-projections-results | core | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| core/09-store-posts | core | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| core/10-store-published-results-queries | core | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| core/11-cleanup-launcher-and-ship-guards | core | yes | 0 | no | Asked for .claude/worktrees/ in .gitignore; decided ship label is his step (D14) |
| core/12-cleanup-config-and-transactions | core | yes | 0 (ticket text reworded once by TPM; no PR send-back) | no | Signed off R12-R14 and the transaction fix |
| core (feature merge into main) | core | n/a | n/a | no | Merged PR #19 into main by hand on 2026-11-29 (merge 872f34a) after adding the `ship` label; ship.yml saw the label only after CI, so its merge path is still unverified live |
| data-providers/01-cleanup-store-and-config-hardening | data-providers | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| data-providers/02-provider-protocols-and-retry | data-providers | yes | 0 (orchestrator-requested extra test removed after review; no criterion send-back) | no | None (Jordan pre-approved ticket merges) |
| data-providers/03-nba-api-schedule-teams-players | data-providers | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| data-providers/04-nba-api-game-logs-team-stats | data-providers | yes | 0 | no | None (Jordan pre-approved ticket merges) |
| data-providers/05-espn-status-provider | data-providers | no | 1 (reviewer found undisclosed team relabelling in fixtures; builder re-trimmed; validator removed strict xfail and fixed a vacuous test) | no | None (Jordan pre-approved ticket merges) |
| data-providers/06-cli-probe-and-probe-workflow | data-providers | yes | 0 (validator rerun after machine sleep) | no | None (Jordan pre-approved ticket merges) |
| data-providers/07-ingest-job-and-command | data-providers | yes | 0 (builder and validator each resumed after machine sleep) | no | None (Jordan pre-approved ticket merges) |
| data-providers/08-approved-comment-ship-workflow | data-providers | yes | 0 (builder and validator each resumed after machine sleep) | no | Decided /approved replaces the ship label (D15) |
| test-cleanup/01-label-hand-edited-fixtures | test-cleanup | yes | 0 | no | Chose to add ticket 07 for the four tests that skip in CI |
| test-cleanup/02-domain-and-store-schema-tests | test-cleanup | yes | 0 | no | None |
| test-cleanup/03-store-posts-results-errors-tests | test-cleanup | yes | 0 | no | Decided the builder opens PRs for validator-only tickets |
| test-cleanup/04-provider-tests | test-cleanup | yes | 0 (validator resumed after session restart) | no | None |
| test-cleanup/05-cli-and-ingest-tests | test-cleanup | yes | 0 | no | None |
| test-cleanup/06-ship-attacker-tests | test-cleanup | yes | 0 | no | None |
| test-cleanup/07-telemetry-checks-without-skips | test-cleanup | yes | 0 | no | Asked for this ticket (no skipped tests in CI) |
| projection-data/01-cleanup-store-row-helpers | projection-data | no | 1 | no | Design and tickets pre-approved by Jordan (standing approval) |
| projection-data/02-cleanup-request-spacing-and-probe-errors | projection-data | yes | 0 | no | None |
| projection-data/03-store-positions-and-league-reads | projection-data | no | 2 | no | None. The TPM amended the ticket twice for gaps the builder and validator found |
| projection-data/04-position-provider-and-fixtures | projection-data | no | 2 | no | None. Round 1 was a design change (R32) the architect made after validation; round 2 was the reviewer |
| projection-data/05-backfill-config-and-probe-position-steps | projection-data | yes | 0 | no | None. The TPM amended the ticket once before validation, for 18 older tests the builder found it did not name |
| projection-data/06-state-branch-and-state-commands | projection-data | yes | 0 | no | None |
| projection-data/07-backfill-and-positions-jobs | projection-data | yes | 0 | no | None |
| projection-data/08-backfill-workflow-and-ops-doc | projection-data | yes | 0 | no | None |
| projection-data/09-state-branch-hardening | projection-data | no | 1 | no | pre-approved by Jordan (standing approval): design R33 and this ticket |

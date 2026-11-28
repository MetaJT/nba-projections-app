# Warnings

Non-blocking findings from the reviewer. The TPM cuts cleanup tickets from this list and
removes the warnings it turned into tickets. A warning that keeps coming back is a sign
that a standard is missing or unclear.

| Ticket | File | Warning | Times seen |
| --- | --- | --- | --- |
| scaffold/01 | nba_bot/cli.py | The `return 0` path for `main([])` is the one uncovered line; it is out of scope for this ticket, but the no-argument behavior should be specified and tested when the subcommands arrive. Decided by the architect (R9, design section 4.10): `main([])` and `state` with no action print help to stderr and return 2. Kept by TPM (core, 2026-11-28): built in feature 3 with the first subcommand, so it goes into a feature 3 ticket; remove this row when that ticket is cut. | 1 |

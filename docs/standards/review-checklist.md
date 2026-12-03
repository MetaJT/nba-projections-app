# Reviewer Checklist

The reviewer runs this list on every ticket's pull request, after the CI gates pass.

## Blocking (goes back to the worker that owns it)

- The change goes beyond the ticket's scope, or touches something listed as out of scope.
- The pull request targets `main` instead of the feature branch, or covers more than one ticket.
- The pull request is over about 400 changed lines, not counting tests. It goes back to the TPM to split.
- A secret appears in code or in saved sample data.
- A package is used that is not on the approved list and has no architect exception with a reason in the pull request.
- A function is missing type hints.
- An acceptance criterion has no test.
- A test calls the real NBA API or Discord.
- A test cannot fail: it always skips in CI, its assertion can never be false, it returns before it asserts, or it does not check what its name says.
- A saved sample data value was edited by hand and is not labeled as hand-edited.
- A project rule is broken: data fetched outside the data-provider interface, the projection method no longer swappable, or a post that could be sent twice.

## Warning (logged in `docs/factory/warnings.md`, does not hold up the pull request)

- Unclear names, or code that is hard to follow.
- Duplicated logic that could be shared.
- A test that can fail but checks less than it could, such as a loose match where an exact one is possible.
- Missing or stale comments and docs.
- Anything else worth a follow-up that breaks no standard.

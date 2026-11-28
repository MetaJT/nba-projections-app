# Baseline Standards

These rules apply to every worker, in any language. They travel to any project.

- One ticket maps to one branch and one pull request.
- A ticket's branch is cut from its feature branch, and its pull request merges back into that feature branch.
- Keep changes small and inside the ticket's scope.
- A pull request stays under about 400 changed lines, not counting tests.
- Never commit straight to `main`.
- No secrets in code.

## Dependencies

- The general standards carry a list of approved packages for each language. The list stays generic: well-known, widely used packages only.
- The architect picks from the approved list when writing the technical design.
- The reviewer blocks any package that is not on the list.
- If a package outside the list is absolutely necessary, the architect can approve it, and the reason is written in the pull request.
- Later: a common repo that holds our own shared packages.

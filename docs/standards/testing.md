# Testing Standards

## Who writes what

- **Builder:** unit tests, written alongside the code.
- **Validator:** integration, functional, and end-to-end tests, written from the ticket's acceptance criteria.

## Rules

- Tests never call the real NBA API or Discord. They use saved sample data.
- Every acceptance criterion maps to at least one test.
- Test coverage must be at least 80%. CI fails the pull request below that.

## CI gates

Every pull request must pass all of these before the reviewer looks at it:

1. Ruff lint and format check
2. mypy type check
3. pytest (all tests pass)
4. Coverage at 80% or higher

## Testing roadmap

The goal is to run this like a production system. The layers are added in phases.

| Phase | When | What is added |
| --- | --- | --- |
| 1 | First build | Unit, integration, functional, and end-to-end tests on every pull request, using saved sample data, with the 80% coverage gate |
| 2 | Once the bot can post | **Staging:** a test Discord channel where every change posts first. **Smoke tests:** a quick check after each deploy that the bot can still fetch data and post. **Monitoring:** an alert to Jordan when a scheduled run fails |
| 3 | Hardening | **Contract tests:** a scheduled job that calls the real NBA API and checks the data still has the expected shape. **Failure tests:** simulate the API being down, rate limits, and duplicate posts |
| 4 | Right after the first pregame posts, alongside launch | **Backtesting:** rerun the model on past games, tune the projection spec's starting values, and fail a model change if accuracy gets worse |

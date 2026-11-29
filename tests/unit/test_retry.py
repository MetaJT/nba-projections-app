"""Unit tests for with_retries and RetryPolicy (no real sleeping)."""

import dataclasses

import pytest

from nba_bot.providers.base import ProviderError
from nba_bot.providers.retry import RetryPolicy, with_retries


class Flaky:
    def __init__(self, fail_times: int | None, result: int = 5) -> None:
        self.fail_times = fail_times  # None means always fail
        self.result = result
        self.calls = 0

    def __call__(self) -> int:
        self.calls += 1
        if self.fail_times is None or self.calls <= self.fail_times:
            raise TimeoutError(f"t{self.calls}")
        return self.result


def test_policy_defaults_and_frozen() -> None:
    p = RetryPolicy()
    assert (p.attempts, p.base_delay_s, p.max_delay_s) == (4, 2.0, 30.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        p.attempts = 1  # type: ignore[misc]


def test_success_first_call_no_sleep() -> None:
    sleeps: list[float] = []
    calls: list[int] = []

    def fn() -> str:
        calls.append(1)
        return "ok"

    assert with_retries(fn, RetryPolicy(), sleeps.append, (TimeoutError,)) == "ok"
    assert len(calls) == 1
    assert sleeps == []


def test_succeeds_after_two_failures() -> None:
    sleeps: list[float] = []
    fn = Flaky(2)
    assert with_retries(fn, RetryPolicy(), sleeps.append, (TimeoutError,)) == 5
    assert fn.calls == 3
    assert sleeps == [2.0, 4.0]


def test_exhausted_raises_provider_error_from_last() -> None:
    sleeps: list[float] = []
    fn = Flaky(None)
    with pytest.raises(ProviderError) as info:
        with_retries(fn, RetryPolicy(), sleeps.append, (TimeoutError,))
    assert fn.calls == 4
    assert sleeps == [2.0, 4.0, 8.0]
    cause = info.value.__cause__
    assert isinstance(cause, TimeoutError)
    assert cause.args == ("t4",)


def test_delay_is_capped() -> None:
    sleeps: list[float] = []
    policy = RetryPolicy(attempts=6, base_delay_s=10.0, max_delay_s=30.0)
    with pytest.raises(ProviderError):
        with_retries(Flaky(None), policy, sleeps.append, (TimeoutError,))
    assert sleeps == [10.0, 20.0, 30.0, 30.0, 30.0]


def test_single_attempt_never_sleeps() -> None:
    sleeps: list[float] = []
    fn = Flaky(None)
    with pytest.raises(ProviderError):
        with_retries(fn, RetryPolicy(attempts=1), sleeps.append, (TimeoutError,))
    assert fn.calls == 1
    assert sleeps == []


def test_non_retryable_propagates_unchanged() -> None:
    sleeps: list[float] = []
    err = KeyError("x")
    calls: list[int] = []

    def fn() -> int:
        calls.append(1)
        raise err

    with pytest.raises(KeyError) as info:
        with_retries(fn, RetryPolicy(), sleeps.append, (TimeoutError,))
    assert info.value is err
    assert len(calls) == 1
    assert sleeps == []

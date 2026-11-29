"""Retry with exponential backoff for network providers."""

from collections.abc import Callable
from dataclasses import dataclass

from nba_bot.providers.base import ProviderError


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 4
    base_delay_s: float = 2.0
    max_delay_s: float = 30.0


def with_retries[T](
    fn: Callable[[], T],
    policy: RetryPolicy,
    sleep: Callable[[float], None],
    retry_on: tuple[type[BaseException], ...],
) -> T:
    """Call fn up to policy.attempts times, sleeping with capped exponential backoff.

    Exceptions not in retry_on propagate unchanged. After the last failed call,
    ProviderError is raised, chained from the last exception.
    """
    last: BaseException | None = None
    for n in range(max(policy.attempts, 1)):
        try:
            return fn()
        except retry_on as exc:
            last = exc
            if n < policy.attempts - 1:
                sleep(min(policy.base_delay_s * 2**n, policy.max_delay_s))
    raise ProviderError(f"gave up after {policy.attempts} attempts: {last!r}") from last

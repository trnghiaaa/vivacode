"""The in-memory sliding-window rate limiter (password reset limit)."""

from vivacode.services.rate_limit import SlidingWindowLimiter


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_limiter_allows_limit_then_refuses_with_retry_after() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter(limit=3, window_seconds=3600, clock=clock)

    assert [limiter.hit("a@example.test") for _ in range(3)] == [None, None, None]
    clock.now += 600
    assert limiter.hit("a@example.test") == 3000


def test_limiter_window_slides() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, clock=clock)
    limiter.hit("k")
    clock.now += 30
    limiter.hit("k")
    assert limiter.hit("k") is not None

    clock.now += 31  # first hit is now outside the window
    assert limiter.hit("k") is None
    assert limiter.hit("k") is not None


def test_limiter_refused_attempts_are_not_counted_and_keys_are_separate() -> None:
    clock = _Clock()
    limiter = SlidingWindowLimiter(limit=1, window_seconds=10, clock=clock)
    limiter.hit("a")
    for _ in range(5):
        assert limiter.hit("a") is not None
    assert limiter.hit("b") is None

    clock.now += 10.5
    assert limiter.hit("a") is None


def test_limiter_does_not_keep_raw_keys() -> None:
    limiter = SlidingWindowLimiter(limit=1, window_seconds=10)
    limiter.hit("lan@example.test")
    assert all("@" not in key for key in limiter._hits)

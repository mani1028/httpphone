"""In-memory limits for failed authentication attempts.

The gateway runs as one process per database (enforced with a lock), so process memory is the right place:
no database writes for attackers, and a restart only forgets recent failures. Each limiter is a sliding window
per key with a bounded number of tracked keys.
"""

import math
import time
from collections import OrderedDict, deque

from .store import Problem

MAX_TRACKED = 10_000


class Window:
    """Allow `limit` failures in `seconds`; the next one is refused until the oldest ages out."""

    def __init__(self, limit: int, seconds: int):
        self.limit = limit
        self.seconds = seconds
        self.hits: OrderedDict[str, deque[float]] = OrderedDict()

    def _recent(self, key: str, now: float) -> deque[float]:
        hits = self.hits.get(key)
        if hits is None:
            return deque()
        while hits and hits[0] <= now - self.seconds:
            hits.popleft()
        if not hits:
            del self.hits[key]
            return deque()
        return hits

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds until another attempt is allowed; 0 when the key is not blocked."""
        now = time.monotonic() if now is None else now
        hits = self._recent(key, now)
        if len(hits) < self.limit:
            return 0
        return max(1, math.ceil(hits[0] + self.seconds - now))

    def fail(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        hits = self._recent(key, now)
        if not hits:
            hits = self.hits[key] = deque()
            while len(self.hits) > MAX_TRACKED:
                self.hits.popitem(last=False)
        else:
            self.hits.move_to_end(key)
        hits.append(now)
        # Never grow beyond what is needed to decide: the newest `limit` failures.
        while len(hits) > self.limit:
            hits.popleft()


def blocked(wait: int, what: str) -> Problem:
    return Problem(429, f"Too many {what}. Retry in {wait}s.", {"Retry-After": str(wait)})


class Throttle:
    """Failed-login, failed-pairing and failed-signature limits.

    * Credentials: an address that keeps presenting unknown keys gets 429 instead of 401. Valid keys are never
      refused, because they carry 256 bits of entropy and a lockout would only let a stranger shut out a customer
      who shares a NAT or proxy address.
    * Pairing: a 6-8 digit code can be guessed, so every attempt (even one with a valid code) is refused once the
      per-address or the global budget of failures is used up. The global budget stops a distributed guesser.
    """

    def __init__(self, scale: float = 1.0):
        def n(value):
            return max(1, int(value * scale))
        self.credentials = Window(n(10), 300)
        self.pair_address = Window(n(5), 600)
        self.pair_global = Window(n(12), 600)
        self.signatures = Window(n(20), 300)
        self.login_user = Window(n(10), 900)
        self.setup_global = Window(n(12), 600)

    # -- credentials -------------------------------------------------------------------------------------
    def credential_failed(self, address: str) -> Problem | None:
        """Record a rejected key. Returns the 429 to send in place of the 401 once the address is over budget."""
        self.credentials.fail(address)
        wait = self.credentials.retry_after(address)
        return blocked(wait, "failed authentication attempts") if wait else None

    def signature_failed(self, address: str) -> Problem | None:
        self.signatures.fail(address)
        wait = self.signatures.retry_after(address)
        return blocked(wait, "invalid signature attempts") if wait else None

    # -- password sign-in and first-run setup ------------------------------------------------------------
    def login_check(self, address: str, username: str) -> None:
        """Refuse before any password is checked once this address, or this username, has failed too often.

        Unlike API keys (256-bit secrets) passwords can be guessed, so even the right password is refused while a
        window is full. Passkeys and the server-side recovery command are not affected by these limits.
        """
        wait = max(self.credentials.retry_after(address), self.login_user.retry_after(username.strip().lower()))
        if wait:
            raise blocked(wait, "failed sign-in attempts")

    def login_failed(self, username: str) -> None:
        self.login_user.fail(username.strip().lower())

    def address_check(self, address: str) -> None:
        """Passkey sign-in: only the per-address window applies (a stranger cannot lock the owner's passkey out)."""
        wait = self.credentials.retry_after(address)
        if wait:
            raise blocked(wait, "failed sign-in attempts")

    def setup_check(self, address: str) -> None:
        wait = max(self.credentials.retry_after(address), self.setup_global.retry_after("*"))
        if wait:
            raise blocked(wait, "failed setup attempts")

    def setup_failed(self) -> None:
        self.setup_global.fail("*")

    # -- pairing -----------------------------------------------------------------------------------------
    def pair_check(self, address: str) -> None:
        wait = max(self.pair_address.retry_after(address), self.pair_global.retry_after("*"))
        if wait:
            raise blocked(wait, "failed pairing attempts")

    def pair_failed(self, address: str) -> None:
        self.pair_address.fail(address)
        self.pair_global.fail("*")

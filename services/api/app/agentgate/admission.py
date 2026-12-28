"""Bound verification work on the ASGI event loop before using worker threads."""

import time

import anyio

from .core import digest


class Busy(Exception):
    pass


class Admission:
    """Per-listener limits. A familiar token still requires full verification."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.window = None
        self.unverified = 0
        self.inflight = 0
        self.attempts = 0
        self.known = set()

    async def verify(self, token, verify):
        window = int(self.clock() // 60)
        if self.window != window:
            self.window = window
            self.attempts = 0
            self.unverified = 0
            self.known.clear()
        if len(token) > 12288 or self.attempts >= 660:
            raise Busy
        fingerprint = digest(token)
        unknown = fingerprint not in self.known
        if unknown and (self.unverified >= 60 or self.inflight >= 8):
            raise Busy
        # Reserve before yielding. Invalid credentials and failures never get refunded.
        self.attempts += 1
        if unknown:
            self.unverified += 1
            self.inflight += 1
        try:
            result = await anyio.to_thread.run_sync(verify, token)
        except BaseException:
            self.known.discard(fingerprint)
            raise
        finally:
            if unknown:
                self.inflight -= 1
        if self.window == window:
            self.known.add(fingerprint)
            if unknown:
                self.unverified -= 1
        return result

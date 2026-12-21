"""Bounded, process-local duplicate and rate protection."""

import math
import threading

from . import config
from .errors import Problem


class PrintState:
    def __init__(self):
        self.lock = threading.Lock()
        self.ip_state = {}
        self.seen = set()

    def check_rate(self, ip, now):
        """Caller holds the lock; remove expired windows before checking."""
        expired = [
            key
            for key, entry in self.ip_state.items()
            if now - entry[0] >= config.DAY
        ]
        for key in expired:
            del self.ip_state[key]
        entry = self.ip_state.get(ip)
        if entry and now < entry[2]:
            wait = math.ceil(entry[2] - now)
            raise Problem(
                429, "Please wait before sending another message.", wait
            )
        if not entry and len(self.ip_state) >= config.MAX_IPS:
            raise Problem(503, "The printer is temporarily unavailable.")

    def reserve(self, ip, digest, now):
        """Reserve before touching the device, even if the write later fails."""
        with self.lock:
            self.check_rate(ip, now)
            if digest in self.seen:
                raise Problem(409, "This message has already been sent.")
            if len(self.seen) >= config.MAX_HASHES:
                raise Problem(503, "The printer is temporarily unavailable.")
            self.update_cooldown(ip, now)
            self.seen.add(digest)

    def update_cooldown(self, ip, now):
        start, count, _ = self.ip_state.get(ip, (now, 0, 0))
        count += 1
        cooldown = 0
        if count >= config.PRINTS_BEFORE_COOLDOWN:
            exponent = min(count - config.PRINTS_BEFORE_COOLDOWN, 11)
            cooldown = config.BASE_COOLDOWN * (2**exponent)
        self.ip_state[ip] = (start, count, now + min(config.DAY, cooldown))

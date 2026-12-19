"""Client-safe errors returned by the endpoint."""


class Problem(Exception):
    def __init__(self, status, message, retry=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry = retry

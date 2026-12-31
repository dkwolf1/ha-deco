"""TPLink Deco Exceptions"""

import aiohttp


class EmptyDataException(Exception):
    """Empty data exception"""


class ForbiddenException(Exception):
    """Forbidden exception"""


class LoginForbiddenException(Exception):
    """Login forbidden exception"""


class LoginInvalidException(Exception):
    """Invalid login exception"""

    def __init__(self, attempts_remaining):
        self.attempts_remaining = attempts_remaining
        super().__init__(
            f"Invalid login credentials. {attempts_remaining} attempts remaining."
        )


class TimeoutException(TimeoutError):
    """Timeout exception"""

    def __init__(self, message=""):
        super().__init__(
            "Timeout exception. If you get a lot of these see"
            f" https://github.com/dkwolf1/ha-deco#timeout-error. {message}"
        )


class TransientConnectionException(aiohttp.ClientError):
    """Retryable connection or incomplete response exception."""


class UnexpectedApiException(Exception):
    """Unexpected API exception"""


class UnsupportedFirmwareException(UnexpectedApiException):
    """The Deco firmware doesn't support the requested call."""

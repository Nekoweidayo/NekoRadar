"""What the Epic claimer needs from a browser, as a small interface.

The real implementation drives the system Edge through Playwright
(playwright_driver.py). Tests use a fake one, so nothing here ever talks to Epic.

Rules every implementation keeps:
- Only the "Place order" button is ever pressed. Payment methods, coupons,
  EULAs and every other control are left alone: anything unexpected is
  reported as a PageState kind, and the claimer falls back to the user.
- Nothing read from the page leaves it except the few facts in PageState
  (no cookies, no tokens, no page HTML).
"""
from __future__ import annotations

from dataclasses import dataclass


# What the checkout page is showing.
READY = "ready"        # the order summary with a "Place order" button
LOGIN = "login"        # Epic wants the user to sign in (or a two-step verification code)
CAPTCHA = "captcha"    # a human-verification challenge
OWNED = "owned"        # Epic says the account already owns it
UNKNOWN = "unknown"    # anything else: an error page, a dialog we don't press, a redesign

# What happened after pressing "Place order".
DONE = "done"


@dataclass
class PageState:
    kind: str
    offer: str = ""               # "<namespace>-<offer id>" the page is checking out, "" if unknown
    total: float | None = None    # the order total shown on the page, None if not found
    missing: str = ""             # for UNKNOWN: which part of the page wasn't found (a redesign?)


class DriverError(Exception):
    """The browser couldn't do what was asked. The message is plain words, safe to log:
    implementations never put page content, cookies or URLs with query strings in it."""


class DriverUnavailable(DriverError):
    """No browser can be started at all (Playwright or Edge missing)."""


class Driver:
    """One browser session over the dedicated, persistent Epic profile."""

    def open_checkout(self, namespace: str, offer_id: str) -> PageState:
        """Open Epic's checkout page for this one offer and say what it shows."""
        raise NotImplementedError

    def place_order(self) -> str:
        """Press "Place order" on the checkout page last opened, and nothing else.
        Returns DONE, CAPTCHA, LOGIN or UNKNOWN."""
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

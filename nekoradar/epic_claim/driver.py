"""What the Epic claimer needs from a browser, as a small interface.

The real implementation drives the system Edge through Playwright
(playwright_driver.py). Tests use a fake one, so nothing here ever talks to Epic.

Rules every implementation keeps:
- Only the "Place order" button is ever pressed. Payment methods, coupons,
  EULAs and every other control are left alone: anything unexpected is
  reported as a PageState kind, and the claimer falls back to the user.
- A human-verification challenge is never answered, clicked or worked around.
  The window can be shown to the user (show(), only once they asked for it) so
  they answer it themselves; the driver only waits and looks (wait_checkout,
  wait_order).
- Nothing read from the page leaves it except the few facts in PageState
  (no cookies, no tokens, no page HTML). One exception stays on this computer: when the
  page isn't recognized, a screenshot and a short summary of it may be kept in the data
  folder, replacing the previous ones (never cookies, never the page's HTML).
"""
from __future__ import annotations

from dataclasses import dataclass

# Epic's checkout page for one offer. The only place this address is written.
CHECKOUT = "https://store.epicgames.com/purchase?offers=1-{namespace}-{offer}"


def checkout_url(namespace: str, offer: str) -> str:
    return CHECKOUT.format(namespace=namespace, offer=offer)


# What the checkout page is showing.
READY = "ready"        # the order summary with a "Place order" button
LOGIN = "login"        # Epic wants the user to sign in (or a two-step verification code)
CAPTCHA = "captcha"    # a visible human-verification challenge
OWNED = "owned"        # no "Place order" button, and Epic says the account already owns it
UNKNOWN = "unknown"    # anything else: an error page, a dialog we don't press, a redesign

# What happened when asked to place the order (CAPTCHA, LOGIN as above).
DONE = "done"              # pressed, and the confirmation appeared
NO_CONFIRMATION = "unsure"  # pressed, but no confirmation appeared: don't press again
NOT_FREE = "not_free"      # not pressed: the total read again just before was not 0
NOT_PRESSED_CAPTCHA = "captcha_not_pressed"  # not pressed: a human-verification challenge is in the way
NOT_PRESSED = "not_pressed"  # not pressed: the button or the total couldn't be found again


# PageState.missing: the parts of the checkout page a driver looks for.
MISSING_BUTTON = "「下訂單」按鈕"
MISSING_TOTAL = "總價"


@dataclass
class PageState:
    kind: str
    offer: str = ""               # "<namespace>-<offer id>" in the checkout page's address, "" if unknown
    total: float | None = None    # the order total shown on the page, None if not found or unclear
    missing: str = ""             # for UNKNOWN: which part of the page wasn't found (a redesign?)
    diagnostic: str = ""          # for UNKNOWN: what was kept on this computer, as the log says it
                                  # ("data 裡（epic-checkout-diagnostic.png 和 .txt）"), "" if nothing


class DriverError(Exception):
    """The browser couldn't do what was asked. The message is plain words, safe to log:
    implementations never put page content, cookies or URLs with query strings in it."""


class DriverUnavailable(DriverError):
    """No browser can be started at all (Playwright missing, Edge can't open the profile)."""


class Driver:
    """One browser session over the dedicated, persistent Epic profile."""

    def open_checkout(self, namespace: str, offer_id: str) -> PageState:
        """Open Epic's checkout page for this one offer and say what it shows."""
        raise NotImplementedError

    def place_order(self) -> str:
        """Read the total once more; when it is 0, press "Place order" and nothing else.
        Returns DONE, NO_CONFIRMATION, CAPTCHA (pressed, and a challenge came up: the order goes
        through once it is answered), LOGIN, NOT_FREE, NOT_PRESSED or NOT_PRESSED_CAPTCHA.

        DriverError may only be raised before pressing (the claimer then hands the giveaway to
        the user). Once the press was attempted, any error returns NO_CONFIRMATION instead:
        the order may have gone through, and the claimer must never press again."""
        raise NotImplementedError

    def show(self) -> None:
        """Bring the browser window in front of the user, who asked for it, to answer a
        human-verification challenge themselves. Nothing on the page is touched."""
        raise NotImplementedError

    def wait_checkout(self, seconds: float, stop=None) -> PageState:
        """Look at the page that is open (no navigation) and say what it shows, like
        open_checkout. While a human-verification challenge shows, keep waiting, up to
        `seconds`: still there then, or stop() said to give up -> CAPTCHA. Once it is gone the
        checkout page gets its usual time to appear. DriverError when the window was closed."""
        raise NotImplementedError

    def wait_order(self, seconds: float, stop=None) -> str:
        """After "Place order" was pressed and a challenge came up: wait while it shows, up to
        `seconds`, for the order's outcome. DONE, LOGIN, CAPTCHA (still showing, or stop() said to
        give up) or NO_CONFIRMATION. Presses nothing, and never raises: the press already happened."""
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

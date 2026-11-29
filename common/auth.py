"""The shared token field, the checks on it when Start is pressed, and the helpers around it."""

import base64
import json
import time

from locust import events

from common.start_checks import start_check

TOKEN_HELP = "All tests, required: localStorage.getItem('rata.token') on sandbox Stackboard"
NEW_TOKEN = "Log in to sandbox Stackboard again and copy a new one"


@events.init_command_line_parser.add_listener
def _token_field(parser):
    # Python runs this module once, so the field is added once even when several tests import it.
    # is_secret masks the value on the form.
    parser.add_argument("--rata-token", type=str, default="", is_secret=True, help=TOKEN_HELP)


def clean_token(value):
    """The token as it goes into the header.

    Copying from the browser console easily takes the quotes around it along ('eyJ...'), and some paste the whole
    header value ("Bearer eyJ..."): both are dropped, so the test doesn't fail with Unauthorized for that.
    """
    value = (value or "").strip().strip("'\"").strip()
    if value[:7].lower() == "bearer ":
        value = value[7:].strip()
    return value


def token(environment):
    """The token typed into the form, or "" when the field is empty."""
    return clean_token(getattr(environment.parsed_options, "rata_token", ""))


def auth_headers(environment):
    return {"Authorization": f"Bearer {token(environment)}"}


def token_expiry(value):
    """When a token stops working (seconds since 1970), read from the token itself; None when it doesn't say.

    The Stackboard token is a JWT: three parts joined by dots, and the middle one is JSON with an `exp` time (the
    backend issues tokens for 1 day). Nothing is sent anywhere, and the signature isn't checked: this only saves a
    run that would fail halfway. The content is never logged.
    """
    parts = clean_token(value).split(".")
    if len(parts) != 3:
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:  # not base64, or not JSON
        return None
    expires = claims.get("exp") if isinstance(claims, dict) else None
    return float(expires) if isinstance(expires, (int, float)) and not isinstance(expires, bool) else None


def duration(seconds):
    """Seconds as short text: "45 s", "12 min", "3 h 5 min", "2 days"."""
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min" if minutes else f"{hours} h"
    return f"{hours // 24} days"


@start_check
def _need_token(start):
    """Start refuses an empty token, an expired one, and one that expires before the Run time is over."""
    value = clean_token(start.text("rata_token"))
    if not value:
        return "Paste your token into rata-token: localStorage.getItem('rata.token') on sandbox Stackboard."
    expires = token_expiry(value)
    if expires is None:
        return None
    left = expires - time.time()
    if left <= 0:
        return f"The token in rata-token expired {duration(-left)} ago. {NEW_TOKEN}."
    run_time = start.run_time
    if run_time and left < run_time:
        return (f"The token in rata-token expires in {duration(left)}, before the Run time "
                f"({start.text('run_time')}) is over. {NEW_TOKEN}, or shorten Run time.")
    return None


def report_missing_token(environment):
    """Show a missing token on the results page (Failures tab), not only in the log.

    On the dashboard, Start already refuses an empty token; this covers runs without it (headless, a dry run).
    """
    environment.events.request.fire(
        request_type="SETUP",
        name="token missing",
        response_time=0,
        response_length=0,
        exception=RuntimeError('Paste a token into "rata-token" (Custom parameters) and start again'),
        context={},
    )

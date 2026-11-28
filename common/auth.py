"""The shared token field and the helpers around it."""

from locust import events

TOKEN_HELP = "All tests, required: localStorage.getItem('rata.token') on sandbox Stackboard"


@events.init_command_line_parser.add_listener
def _token_field(parser):
    # Python runs this module once, so the field is added once even when several tests import it.
    # is_secret masks the value on the form.
    parser.add_argument("--rata-token", type=str, default="", is_secret=True, help=TOKEN_HELP)


def token(environment):
    """The token typed into the form, or "" when the field is empty."""
    return (getattr(environment.parsed_options, "rata_token", "") or "").strip()


def auth_headers(environment):
    return {"Authorization": f"Bearer {token(environment)}"}


def report_missing_token(environment):
    """Show a missing token on the results page (Failures tab), not only in the log."""
    environment.events.request.fire(
        request_type="SETUP",
        name="token missing",
        response_time=0,
        response_length=0,
        exception=RuntimeError('Paste a token into "rata-token" (Custom parameters) and start again'),
        context={},
    )

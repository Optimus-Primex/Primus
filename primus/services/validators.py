"""Input validation and SSRF protection helpers.

Because Primus makes outbound HTTP requests to user supplied URLs, URL
validation is a security boundary.  We always validate the *shape* of a URL and
-- at request time -- verify that the host resolves only to public addresses
unless ``PRIMUS_ALLOW_PRIVATE_TARGETS`` is enabled.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse

ALLOWED_METHODS = {"GET", "HEAD"}
ALLOWED_SCHEMES = {"http", "https"}
MAX_REDIRECTS = 5

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,64}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
EXPECTED_STATUS_MIN = 100
EXPECTED_STATUS_MAX = 599
STATUS_SINGLE_RE = re.compile(r"^[0-9]+$")
STATUS_RANGE_RE = re.compile(r"^([0-9]+)\s*-\s*([0-9]+)$")


class ValidationError(ValueError):
    """Raised when untrusted input fails validation."""


class PublicOnlyRedirectHandler(urlrequest.HTTPRedirectHandler):
    """Follow redirects only while every hop stays on a public HTTP(S) host.

    ``urllib`` follows redirects by default, so validating only the original
    URL would let a permitted public host redirect the checker into loopback or
    cloud metadata endpoints.  Each redirect target is re-validated here; an
    unsafe hop aborts the request with :class:`URLError`.  When
    ``require_https`` is set, plain-HTTP hops are rejected as well.

    The handler can also be configured to stop at the first redirect
    (``follow_redirects=False``), cap the number of hops, and record the chain
    of URLs it visited so callers can surface it alongside a check result.
    """

    def __init__(
        self,
        allow_private: bool = False,
        require_https: bool = False,
        *,
        follow_redirects: bool = True,
        max_redirects: int = MAX_REDIRECTS,
        initial_url: str | None = None,
    ) -> None:
        super().__init__()
        self.allow_private = allow_private
        self.require_https = require_https
        self.follow_redirects = follow_redirects
        self.max_redirects = max(0, int(max_redirects))
        self.redirect_chain: list[str] = []
        #: The target of the first redirect when ``follow_redirects`` is false.
        self.blocked_location: str | None = None
        self._visited = {initial_url} if initial_url else set()
        # Our own checks produce clearer errors; keep the stdlib limits out of
        # the way while still bounding pathological responses.
        self.max_redirections = self.max_redirects + 1
        self.max_repeats = self.max_redirects + 1

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        absolute = urljoin(req.full_url, newurl)
        parsed = urlparse(absolute)
        if parsed.scheme.lower() not in ALLOWED_SCHEMES:
            raise URLError(f"redirect to unsupported scheme: {parsed.scheme!r}")
        if self.require_https and parsed.scheme.lower() != "https":
            raise URLError("redirect to non-HTTPS target blocked")
        if not parsed.hostname:
            raise URLError("redirect target has no hostname")
        try:
            assert_public_host(parsed.hostname, self.allow_private)
        except ValidationError as exc:
            raise URLError(f"redirect blocked: {exc}") from exc

        if not self.follow_redirects:
            self.blocked_location = absolute
            # Surface the 3xx response itself instead of following it.
            raise HTTPError(absolute, code, msg, headers, fp)

        if absolute in self._visited:
            raise URLError(f"redirect loop detected at {absolute}")
        if len(self.redirect_chain) >= self.max_redirects:
            raise URLError(f"too many redirects (max {self.max_redirects})")

        self._visited.add(absolute)
        self.redirect_chain.append(absolute)
        return super().redirect_request(req, fp, code, msg, headers, absolute)


def build_safe_opener_with_handler(
    allow_private: bool = False,
    *,
    require_https: bool = False,
    follow_redirects: bool = True,
    max_redirects: int = MAX_REDIRECTS,
    initial_url: str | None = None,
) -> tuple[urlrequest.OpenerDirector, PublicOnlyRedirectHandler]:
    """Build an opener and return it together with its redirect handler."""

    handler = PublicOnlyRedirectHandler(
        allow_private,
        require_https=require_https,
        follow_redirects=follow_redirects,
        max_redirects=max_redirects,
        initial_url=initial_url,
    )
    opener = urlrequest.build_opener(handler)
    opener.max_redirections = handler.max_redirects
    return opener, handler


def build_safe_opener(
    allow_private: bool = False, *, require_https: bool = False
) -> urlrequest.OpenerDirector:
    """Build an opener that re-applies the SSRF guard on every redirect hop."""

    opener, _handler = build_safe_opener_with_handler(allow_private, require_https=require_https)
    return opener


def assert_public_host(hostname: str, allow_private: bool = False) -> None:
    """Ensure ``hostname`` never resolves to a private/internal address.

    Disabled entirely when ``allow_private`` is true (self-hosted users often
    monitor internal services).
    """

    if allow_private:
        return
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ValidationError(f"Could not resolve host: {hostname}") from exc
    for info in infos:
        address = info[4][0]
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValidationError(
                "Target host resolves to a non-public address; "
                "set PRIMUS_ALLOW_PRIVATE_TARGETS=1 to monitor internal services"
            )


def validate_url(url: str, allow_private: bool = False, resolve: bool = False) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValidationError("url is required")
    url = url.strip()
    if len(url) > 2048:
        raise ValidationError("url must be at most 2048 characters")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValidationError("url scheme must be http or https")
    if not parsed.hostname:
        raise ValidationError("url must include a hostname")
    if parsed.username or parsed.password:
        raise ValidationError("credentials embedded in the url are not allowed")
    # Reject control characters and raw whitespace that could be used for
    # header injection or ambiguous parsing.
    if any(ord(char) < 32 for char in url):
        raise ValidationError("url contains invalid control characters")
    if any(char.isspace() for char in url):
        raise ValidationError("url must not contain whitespace (use %20)")
    if resolve:
        assert_public_host(parsed.hostname, allow_private)
    return url


def _clean_int(value, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be an integer") from None


def parse_expected_status(value) -> tuple[int, int]:
    """Parse an expected status code or inclusive ``A-B`` range.

    Accepts an integer or a string containing a single code or range (with
    optional surrounding/separator whitespace).  Returns ``(start, end)`` and
    raises :class:`ValidationError` for malformed, reversed, or out-of-bounds
    values.
    """

    if isinstance(value, bool):
        raise ValidationError("expected_status must be an HTTP status code or range like 200-299")
    if isinstance(value, int):
        start = end = value
    elif isinstance(value, str):
        text = value.strip()
        match = STATUS_RANGE_RE.match(text)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
        elif STATUS_SINGLE_RE.match(text):
            start = end = int(text)
        else:
            raise ValidationError(
                "expected_status must be an HTTP status code or range like 200-299"
            )
    else:
        raise ValidationError("expected_status must be an HTTP status code or range like 200-299")

    if not (
        EXPECTED_STATUS_MIN <= start <= EXPECTED_STATUS_MAX
        and EXPECTED_STATUS_MIN <= end <= EXPECTED_STATUS_MAX
    ):
        raise ValidationError(
            f"expected_status must be between {EXPECTED_STATUS_MIN} and {EXPECTED_STATUS_MAX}"
        )
    if start > end:
        raise ValidationError("expected_status range start must not exceed end")
    return start, end


def normalize_expected_status(value) -> str:
    """Return the canonical stored form of an expected status code/range."""

    start, end = parse_expected_status(value)
    return str(start) if start == end else f"{start}-{end}"


def expected_status_matches(expected_status, status_code: int | None) -> bool:
    """Return whether ``status_code`` falls within ``expected_status``."""

    if status_code is None:
        return False
    start, end = parse_expected_status(expected_status)
    try:
        code = int(status_code)
    except (TypeError, ValueError):
        return False
    return start <= code <= end


def validate_monitor_payload(data: dict, config, partial: bool = False) -> dict:
    """Validate and normalise a monitor create/update payload.

    Returns a dict containing only the fields that were supplied.  Raises
    :class:`ValidationError` on the first problem (the API surfaces the message).
    """

    # Imported lazily to avoid a circular import: the built-in check types
    # import the SSRF helpers from this module.
    from .check_types import DEFAULT_TYPE, get_check_type

    if not isinstance(data, dict):
        raise ValidationError("payload must be a JSON object")

    cleaned: dict = {}
    allow_private = config["PRIMUS_ALLOW_PRIVATE_TARGETS"]
    defaults = {
        "method": "GET",
        "expected_status": "200",
        "timeout_seconds": config["PRIMUS_DEFAULT_TIMEOUT"],
        "interval_seconds": config["PRIMUS_MIN_INTERVAL"] * 10,
        "enabled": True,
    }

    # Resolve the check type first: it decides whether a URL is required and
    # how the type-specific configuration is validated.
    requested_type = str(data.get("type") or DEFAULT_TYPE).strip().lower()
    check_type = get_check_type(requested_type)
    if check_type is None:
        raise ValidationError(f"unknown monitor type: {requested_type!r}")

    if not partial:
        if not data.get("name"):
            raise ValidationError("name is required")
        if check_type.requires_url and not data.get("url"):
            raise ValidationError("url is required")

    if "type" in data or not partial:
        cleaned["type"] = check_type.slug

    if "type_config" in data:
        raw_config = data["type_config"]
        if raw_config is None:
            raw_config = {}
        if not isinstance(raw_config, dict):
            raise ValidationError("type_config must be a JSON object")
        cleaned["type_config"] = check_type.validate_config(raw_config, config)
    elif not partial:
        cleaned["type_config"] = check_type.validate_config({}, config)
    elif "type" in data:
        # Type changed without supplying a new config: fall back to defaults
        # rather than carrying over configuration from the old type.
        cleaned["type_config"] = check_type.validate_config({}, config)

    if "name" in data:
        name = str(data["name"]).strip()
        if not name:
            raise ValidationError("name must not be empty")
        if len(name) > 120:
            raise ValidationError("name must be at most 120 characters")
        cleaned["name"] = name

    if "url" in data:
        cleaned["url"] = validate_url(data["url"], allow_private=allow_private, resolve=False)

    if "method" in data:
        method = str(data["method"]).strip().upper()
        if method not in ALLOWED_METHODS:
            raise ValidationError("method must be GET or HEAD")
        cleaned["method"] = method

    if "expected_status" in data:
        cleaned["expected_status"] = normalize_expected_status(data["expected_status"])

    if "timeout_seconds" in data:
        timeout = _clean_int(data["timeout_seconds"], "timeout_seconds")
        if not 1 <= timeout <= config["PRIMUS_MAX_TIMEOUT"]:
            raise ValidationError(
                f"timeout_seconds must be between 1 and {config['PRIMUS_MAX_TIMEOUT']}"
            )
        cleaned["timeout_seconds"] = timeout

    if "interval_seconds" in data:
        interval = _clean_int(data["interval_seconds"], "interval_seconds")
        if not config["PRIMUS_MIN_INTERVAL"] <= interval <= config["PRIMUS_MAX_INTERVAL"]:
            raise ValidationError(
                "interval_seconds must be between "
                f"{config['PRIMUS_MIN_INTERVAL']} and {config['PRIMUS_MAX_INTERVAL']}"
            )
        cleaned["interval_seconds"] = interval

    if "enabled" in data:
        cleaned["enabled"] = bool(data["enabled"])

    if not partial:
        for field, value in defaults.items():
            cleaned.setdefault(field, value)

    return cleaned


def validate_user_credentials(username, email, password, config) -> dict:
    """Validate registration/CLI credentials, returning normalised values."""

    if not isinstance(username, str) or not USERNAME_RE.match(username.strip()):
        raise ValidationError(
            "username must be 3-64 characters using letters, digits, '.', '_' or '-'"
        )
    if not isinstance(email, str) or len(email) > 255 or not EMAIL_RE.match(email.strip()):
        raise ValidationError("a valid email address is required")
    min_length = config.get("PRIMUS_PASSWORD_MIN_LENGTH", 8)
    if not isinstance(password, str) or len(password) < min_length:
        raise ValidationError(f"password must be at least {min_length} characters")
    return {
        "username": username.strip(),
        "email": email.strip().lower(),
        "password": password,
    }

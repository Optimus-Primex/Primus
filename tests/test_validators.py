"""Tests for the validation and SSRF-protection helpers."""

from __future__ import annotations

from urllib import request as urlrequest
from urllib.error import URLError

import pytest

from primus.services.check_types.stellar import common
from primus.services.validators import (
    PublicOnlyRedirectHandler,
    ValidationError,
    assert_public_host,
    build_safe_opener,
    expected_status_matches,
    normalize_expected_status,
    parse_expected_status,
    validate_monitor_payload,
    validate_url,
    validate_user_credentials,
)

VALID_ACCOUNT = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"
VALID_CONTRACT = "CAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABSC4"


@pytest.mark.parametrize(
    "validator,valid,wrong_type",
    [
        (common.is_account_id, VALID_ACCOUNT, VALID_CONTRACT),
        (common.is_contract_id, VALID_CONTRACT, VALID_ACCOUNT),
    ],
)
def test_stellar_strkeys_require_valid_checksums_and_address_types(validator, valid, wrong_type):
    assert validator(valid)
    assert not validator(valid[:-1] + "A")
    assert not validator(valid[0] + "A" * 55)
    assert not validator(wrong_type)
    for invalid in (None, 123, b"address", "", valid.lower(), valid + " "):
        assert not validator(invalid)


@pytest.mark.parametrize(
    "monitor_type,field,address",
    [
        ("stellar-account", "account_id", VALID_ACCOUNT),
        ("soroban-contract", "contract_id", VALID_CONTRACT),
        ("stellar-asset", "asset_issuer", VALID_ACCOUNT),
    ],
)
def test_stellar_monitor_validation_rejects_checksum_typos(app, monitor_type, field, address):
    payload = {
        "name": "Stellar checksum check",
        "url": "https://example.com",
        "type": monitor_type,
        "type_config": {field: address, "asset_code": "USDC"},
    }
    assert validate_monitor_payload(payload, app.config)["type_config"][field] == address
    payload["type_config"][field] = address[:-1] + "A"
    with pytest.raises(ValidationError, match=field):
        validate_monitor_payload(payload, app.config)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://example.com/path?query=1",
        "https://sub.example.com:8443/health",
    ],
)
def test_validate_url_accepts_http_and_https(url):
    assert validate_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://example.com",
        "javascript:alert(1)",
        "https://user:pass@example.com",
        "https://",
        "https://exa mple.com",
    ],
)
def test_validate_url_rejects_bad_input(url):
    with pytest.raises(ValidationError):
        validate_url(url)


def test_validate_url_rejects_control_characters():
    with pytest.raises(ValidationError):
        validate_url("https://example.com/\r\nHost: evil")


def test_public_host_guard_blocks_loopback():
    with pytest.raises(ValidationError):
        assert_public_host("127.0.0.1")


def test_public_host_guard_can_be_disabled():
    assert_public_host("127.0.0.1", allow_private=True)


def test_redirect_handler_blocks_private_targets():
    handler = PublicOnlyRedirectHandler(allow_private=False)
    request = urlrequest.Request("https://example.com/")
    with pytest.raises(URLError, match="redirect blocked"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://127.0.0.1/admin")


def test_redirect_handler_blocks_non_http_schemes():
    handler = PublicOnlyRedirectHandler(allow_private=False)
    request = urlrequest.Request("https://example.com/")
    with pytest.raises(URLError, match="unsupported scheme"):
        handler.redirect_request(request, None, 302, "Found", {}, "file:///etc/passwd")


def test_safe_opener_sets_a_redirect_limit():
    assert build_safe_opener().max_redirections == 5


def test_validate_monitor_payload_applies_defaults(app):
    cleaned = validate_monitor_payload(
        {"name": "My site", "url": "https://example.com"}, app.config
    )
    assert cleaned["name"] == "My site"
    assert cleaned["method"] == "GET"
    assert cleaned["expected_status"] == "200"
    assert cleaned["enabled"] is True
    assert cleaned["interval_seconds"] > 0


def test_validate_monitor_payload_requires_fields(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload({"name": "no url"}, app.config)


def test_validate_monitor_payload_rejects_bad_interval(app):
    too_small = app.config["PRIMUS_MIN_INTERVAL"] - 1
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {"name": "x", "url": "https://example.com", "interval_seconds": too_small},
            app.config,
        )


def test_validate_monitor_payload_rejects_bad_method(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {"name": "x", "url": "https://example.com", "method": "POST"}, app.config
        )


@pytest.mark.parametrize(
    "value,expected",
    [
        (200, "200"),
        ("200", "200"),
        (" 201 ", "201"),
        ("200-299", "200-299"),
        (" 200 - 299 ", "200-299"),
        ("100-599", "100-599"),
        ("204-204", "204"),
    ],
)
def test_normalize_expected_status_accepts_codes_and_ranges(value, expected):
    assert normalize_expected_status(value) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (200, (200, 200)),
        ("200", (200, 200)),
        (" 200 - 299 ", (200, 299)),
    ],
)
def test_parse_expected_status_returns_bounds(value, expected):
    assert parse_expected_status(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        "abc",
        "2xx",
        "200-",
        "-299",
        "200-299-400",
        "200.5",
        "99",
        "600",
        "099-200",
        "200-600",
        "299-200",
        "200-100",
        None,
        200.0,
        True,
        False,
        [],
    ],
)
def test_expected_status_rejects_malformed_or_out_of_bounds(value):
    with pytest.raises(ValidationError, match="expected_status"):
        normalize_expected_status(value)


@pytest.mark.parametrize(
    "value,expected", [("200-299", "200-299"), (" 200 ", "200"), (200, "200")]
)
def test_validate_monitor_payload_normalises_expected_status(app, value, expected):
    cleaned = validate_monitor_payload(
        {"name": "x", "url": "https://example.com", "expected_status": value}, app.config
    )
    assert cleaned["expected_status"] == expected


@pytest.mark.parametrize("value", ["200-", "299-200", "600", "abc", "200-299-300"])
def test_validate_monitor_payload_rejects_bad_expected_status(app, value):
    with pytest.raises(ValidationError, match="expected_status"):
        validate_monitor_payload(
            {"name": "x", "url": "https://example.com", "expected_status": value}, app.config
        )


@pytest.mark.parametrize(
    "expected_status,code,matches",
    [
        (200, 200, True),
        ("200", 200, True),
        ("200-299", 200, True),
        ("200-299", 201, True),
        ("200-299", 204, True),
        ("200-299", 299, True),
        ("200-299", 500, False),
        ("200-299", 199, False),
        ("200-299", None, False),
    ],
)
def test_expected_status_matches_supports_ranges(expected_status, code, matches):
    assert expected_status_matches(expected_status, code) is matches


def test_validate_user_credentials_normalises_email(app):
    cleaned = validate_user_credentials("Alice_1", "Alice@Example.COM", "supersecret", app.config)
    assert cleaned["email"] == "alice@example.com"
    assert cleaned["username"] == "Alice_1"


@pytest.mark.parametrize(
    "username,email,password",
    [
        ("ab", "a@b.com", "supersecret"),
        ("okname", "not-an-email", "supersecret"),
        ("okname", "a@b.com", "short"),
    ],
)
def test_validate_user_credentials_rejects_bad_input(app, username, email, password):
    with pytest.raises(ValidationError):
        validate_user_credentials(username, email, password, app.config)

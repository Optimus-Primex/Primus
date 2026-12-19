"""Stellar SEP-10 (Web Authentication) endpoint check type.

Calls a SEP-10 challenge endpoint (``GET <endpoint>?account=<G...>``) — either
directly via ``monitor.url`` + optional ``endpoint_path``, or discovered from
``/.well-known/stellar.toml`` (``WEB_AUTH_ENDPOINT``) when
``discover_toml=True`` — and validates the returned challenge transaction shape
according to SEP-10 (HTTP 200 JSON, valid ``TransactionEnvelope`` XDR, sequence
number ``0``, non-expired time bounds, ``ManageData`` operation, server
signature, and matching network passphrase).
"""

from __future__ import annotations

import time
import tomllib
from urllib.parse import urlencode, urlparse

from ...validators import ValidationError, assert_public_host
from .. import _http_json
from ..base import DEFAULT_USER_AGENT, CheckResult, CheckType, truncate
from . import common

#: Default synthetic probe account used when ``account_id`` is not supplied.
DEFAULT_PROBE_ACCOUNT = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"
WEB_AUTH_ENDPOINT_KEY = "WEB_AUTH_ENDPOINT"
SIGNING_KEY_FIELD = "SIGNING_KEY"


def _validate_https_target(url: str, allow_private: bool, label: str) -> str | None:
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        scheme = parsed.scheme or "no scheme"
        return f"{label} must use HTTPS (got {scheme!r})"
    if not parsed.hostname:
        return f"{label} must include a hostname"
    try:
        assert_public_host(parsed.hostname, allow_private)
    except ValidationError as exc:
        return str(exc)
    return None


def _build_endpoint_url(base_url: str, endpoint_path: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    path = (endpoint_path or "").strip()
    if not path:
        return base
    if not path.startswith("/"):
        path = "/" + path
    return f"{base}{path}"


def _clean_endpoint_path(value) -> str:
    path = str(value or "").strip()
    if not path:
        return ""
    if "://" in path or any(ch.isspace() for ch in path) or any(ord(ch) < 32 for ch in path):
        raise ValidationError("endpoint_path must be a relative URL path without whitespace")
    if not path.startswith("/"):
        path = "/" + path
    return path


def _validate_challenge_envelope(
    tx_xdr: str,
    network_passphrase: str,
    *,
    expected_signing_key: str = "",
) -> tuple[dict | None, str | None]:
    """Parse and validate a SEP-10 challenge transaction envelope."""

    from stellar_sdk import ManageData, TransactionEnvelope

    try:
        envelope = TransactionEnvelope.from_xdr(tx_xdr, network_passphrase)
    except Exception as exc:
        return None, f"invalid SEP-10 challenge transaction XDR: {exc}"

    tx = envelope.transaction
    if tx.sequence != 0:
        return None, f"SEP-10 challenge transaction must have sequence 0 (got {tx.sequence})"

    if not envelope.signatures:
        return None, "SEP-10 challenge transaction has no server signature"

    if not tx.operations or not isinstance(tx.operations[0], ManageData):
        return None, "SEP-10 challenge transaction first operation must be ManageData"

    tb = tx.preconditions.time_bounds if tx.preconditions else None
    if tb is None or tb.max_time <= 0 or tb.min_time >= tb.max_time:
        return None, "SEP-10 challenge transaction is missing valid time_bounds"

    now = int(time.time())
    if tb.max_time <= now:
        return None, "SEP-10 challenge transaction is already expired"

    server_account = tx.source.account_id
    if expected_signing_key and server_account != expected_signing_key:
        return (
            None,
            f"SEP-10 challenge source {server_account} does not match signing_key {expected_signing_key}",
        )

    return {
        "server_account": server_account,
        "operations_count": len(tx.operations),
        "signatures_count": len(envelope.signatures),
        "time_bounds_valid": True,
        "expires_in_seconds": max(0, tb.max_time - now),
    }, None


class StellarSep10Check(CheckType):
    slug = "stellar-sep10"
    label = "Stellar SEP-10 Auth"
    description = "Verify a Stellar SEP-10 Web Authentication challenge endpoint."
    requires_url = True
    default_config = {
        "network": common.DEFAULT_NETWORK,
        "account_id": DEFAULT_PROBE_ACCOUNT,
        "endpoint_path": "",
        "home_domain": "",
        "signing_key": "",
        "verify_passphrase": True,
        "discover_toml": False,
    }

    def validate_config(self, config=None, app_config=None) -> dict:
        cleaned = dict(self.default_config)
        cleaned.update(config or {})
        cleaned["network"] = common.normalise_network(cleaned.get("network"))

        account_id = str(cleaned.get("account_id") or DEFAULT_PROBE_ACCOUNT).strip()
        if not common.is_account_id(account_id):
            raise ValidationError("account_id must be a Stellar account id (G...)")
        cleaned["account_id"] = account_id

        cleaned["endpoint_path"] = _clean_endpoint_path(cleaned.get("endpoint_path"))
        cleaned["home_domain"] = str(cleaned.get("home_domain") or "").strip()

        signing_key = str(cleaned.get("signing_key") or "").strip()
        if signing_key and not common.is_account_id(signing_key):
            raise ValidationError("signing_key must be a Stellar account id (G...)")
        cleaned["signing_key"] = signing_key

        cleaned["verify_passphrase"] = bool(cleaned.get("verify_passphrase", True))
        cleaned["discover_toml"] = bool(cleaned.get("discover_toml", False))
        return cleaned

    def run(self, monitor, *, allow_private=False, user_agent=DEFAULT_USER_AGENT):
        config = {**self.default_config, **(monitor.type_config or {})}
        network = common.normalise_network(config.get("network"))
        expected_passphrase = common.NETWORKS[network]["passphrase"]

        account_id = str(config.get("account_id") or DEFAULT_PROBE_ACCOUNT).strip()
        if not common.is_account_id(account_id):
            return CheckResult(False, None, None, "account_id is not a valid Stellar G-address")

        endpoint_path = str(config.get("endpoint_path") or "").strip()
        home_domain = str(config.get("home_domain") or "").strip()
        signing_key = str(config.get("signing_key") or "").strip()
        verify_passphrase = bool(config.get("verify_passphrase", True))
        discover_toml = bool(config.get("discover_toml", False))

        base_url = (monitor.url or "").strip()
        target_error = _validate_https_target(base_url, allow_private, "SEP-10 endpoint")
        if target_error:
            return CheckResult(False, None, None, truncate(target_error))

        auth_endpoint = _build_endpoint_url(base_url, endpoint_path)
        total_latency = 0.0

        if discover_toml:
            parsed_home = urlparse(base_url)
            toml_url = f"https://{parsed_home.netloc}/.well-known/stellar.toml"
            try:
                toml_code, toml_text, toml_latency = _http_json.request_text(
                    toml_url,
                    timeout=monitor.timeout_seconds,
                    user_agent=user_agent,
                    allow_private=allow_private,
                    require_https=True,
                )
            except _http_json.HttpJsonError as exc:
                return CheckResult(False, None, None, truncate(f"stellar.toml: {exc}"))
            total_latency += toml_latency
            if toml_code != 200 or not toml_text:
                return CheckResult(
                    False,
                    toml_code,
                    round(total_latency, 2),
                    truncate(f"stellar.toml returned HTTP {toml_code}"),
                )
            try:
                toml_data = tomllib.loads(toml_text)
            except tomllib.TOMLDecodeError as exc:
                return CheckResult(
                    False,
                    toml_code,
                    round(total_latency, 2),
                    truncate(f"invalid stellar.toml: {exc}"),
                )
            discovered = str(toml_data.get(WEB_AUTH_ENDPOINT_KEY) or "").strip()
            if not discovered:
                return CheckResult(
                    False,
                    toml_code,
                    round(total_latency, 2),
                    f"stellar.toml is missing {WEB_AUTH_ENDPOINT_KEY}",
                )
            discovered_err = _validate_https_target(
                discovered, allow_private, WEB_AUTH_ENDPOINT_KEY
            )
            if discovered_err:
                return CheckResult(False, toml_code, round(total_latency, 2), truncate(discovered_err))
            auth_endpoint = discovered
            if not signing_key and isinstance(toml_data.get(SIGNING_KEY_FIELD), str):
                signing_key = toml_data[SIGNING_KEY_FIELD].strip()

        query = {"account": account_id}
        if home_domain:
            query["home_domain"] = home_domain
        separator = "&" if "?" in auth_endpoint else "?"
        challenge_url = f"{auth_endpoint}{separator}{urlencode(query)}"

        try:
            code, data, latency = _http_json.request_json(
                challenge_url,
                timeout=monitor.timeout_seconds,
                user_agent=user_agent,
                allow_private=allow_private,
                require_https=True,
            )
        except _http_json.HttpJsonError as exc:
            return CheckResult(False, None, round(total_latency, 2) or None, truncate(str(exc)))

        total_latency = round(total_latency + latency, 2)
        detail = {
            "network": network,
            "auth_endpoint": auth_endpoint,
            "account_id": account_id,
        }

        if code != 200 or not isinstance(data, dict):
            return CheckResult(
                False,
                code,
                total_latency,
                truncate(f"SEP-10 endpoint returned HTTP {code}"),
                detail,
            )

        tx_xdr = data.get("transaction")
        if not isinstance(tx_xdr, str) or not tx_xdr.strip():
            return CheckResult(
                False,
                code,
                total_latency,
                "SEP-10 response missing 'transaction' XDR string",
                detail,
            )

        reported_passphrase = data.get("network_passphrase")
        if reported_passphrase is not None:
            if not isinstance(reported_passphrase, str) or not reported_passphrase.strip():
                return CheckResult(
                    False,
                    code,
                    total_latency,
                    "SEP-10 response has invalid 'network_passphrase'",
                    detail,
                )
            detail["network_passphrase"] = reported_passphrase
            if verify_passphrase and reported_passphrase != expected_passphrase:
                return CheckResult(
                    False,
                    code,
                    total_latency,
                    "SEP-10 network_passphrase does not match configured network",
                    detail,
                )

        envelope_detail, envelope_error = _validate_challenge_envelope(
            tx_xdr.strip(),
            reported_passphrase or expected_passphrase,
            expected_signing_key=signing_key,
        )
        if envelope_error is not None:
            return CheckResult(False, code, total_latency, truncate(envelope_error), detail)

        detail.update(envelope_detail or {})
        return CheckResult(True, code, total_latency, detail=detail)

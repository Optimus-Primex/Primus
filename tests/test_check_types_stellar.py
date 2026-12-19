"""Tests for the Stellar / Soroban check types (network calls are mocked)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fixtures.anchor import (
    SEP24_DISABLED,
    SEP24_INFO,
    SEP31_INFO,
    STELLAR_TOML,
    TOML_INVALID,
    TOML_SEP24_ONLY,
    TOML_WITHOUT_SERVERS,
)

from primus.services.check_types import available_types, get_check_type
from primus.services.check_types.stellar import common
from primus.services.validators import ValidationError, validate_monitor_payload

REQUEST_JSON = "primus.services.check_types._http_json.request_json"
REQUEST_TEXT = "primus.services.check_types._http_json.request_text"
JSON_RPC = "primus.services.check_types._http_json.json_rpc"
ANCHOR_PUBLIC_HOST = "primus.services.check_types.stellar.anchor.assert_public_host"

ACCOUNT_ID = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"
CONTRACT_ID = "CAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABSC4"
ISSUER_ID = "GAAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQDZ7H"


def now_iso(offset_seconds: int = 0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=offset_seconds)).isoformat()


def make_monitor(**overrides):
    values = {
        "type": "stellar-horizon",
        "url": "https://horizon.stellar.org",
        "timeout_seconds": 5,
        "type_config": {},
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def fake_request_json(code, data, latency=4.0):
    def _fake(*args, **kwargs):
        return code, data, latency

    return _fake


# -- registry ---------------------------------------------------------------
def test_stellar_types_are_registered():
    slugs = {check_type.slug for check_type in available_types()}
    assert {
        "stellar-horizon",
        "soroban-rpc",
        "soroban-contract",
        "stellar-account",
        "stellar-asset",
        "stellar-anchor",
        "stellar-sep10",
    } <= slugs


# -- Horizon ----------------------------------------------------------------
def test_horizon_success(monkeypatch):
    data = {
        "_embedded": {
            "records": [{"sequence": 100, "closed_at": now_iso(), "protocol_version": 20}]
        }
    }
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, data))
    result = get_check_type("stellar-horizon").run(make_monitor(), allow_private=True)
    assert result.success
    assert result.detail["latest_ledger"] == 100
    assert result.detail["ledger_lag_seconds"] is not None


def test_horizon_stale_ledger_fails(monkeypatch):
    data = {"_embedded": {"records": [{"sequence": 9, "closed_at": now_iso(-600)}]}}
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, data))
    monitor = make_monitor(type_config={"max_ledger_lag_seconds": 30})
    result = get_check_type("stellar-horizon").run(monitor, allow_private=True)
    assert not result.success
    assert "lag" in result.error.lower()


def test_horizon_http_error_fails(monkeypatch):
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(503, None))
    result = get_check_type("stellar-horizon").run(make_monitor(), allow_private=True)
    assert not result.success


def test_horizon_no_ledgers_fails(monkeypatch):
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, {"_embedded": {"records": []}}))
    result = get_check_type("stellar-horizon").run(make_monitor(), allow_private=True)
    assert not result.success
    assert "no ledgers" in result.error.lower()


# -- Soroban RPC ------------------------------------------------------------
def _rpc_stub(latest, health=None, network=None):
    def _fake(url, method, params=None, **kwargs):
        if method == "getLatestLedger":
            return latest, None, 5.0
        if method == "getHealth":
            return health, None, 5.0
        if method == "getNetwork":
            return network, None, 5.0
        raise AssertionError(f"unexpected method {method}")

    return _fake


def test_soroban_rpc_success(monkeypatch):
    stub = _rpc_stub(
        {"sequence": 1000, "protocolVersion": 20, "closeTime": now_iso()},
        {"status": "healthy", "latestLedger": 1000},
        {"passphrase": common.NETWORKS["testnet"]["passphrase"]},
    )
    monkeypatch.setattr(JSON_RPC, stub)
    monitor = make_monitor(type="soroban-rpc", type_config={"network": "testnet"})
    result = get_check_type("soroban-rpc").run(monitor, allow_private=True)
    assert result.success
    assert result.detail["latest_ledger"] == 1000


def test_soroban_rpc_unhealthy_fails(monkeypatch):
    stub = _rpc_stub(
        {"sequence": 10, "closeTime": now_iso()},
        {"status": "unhealthy"},
        {"passphrase": common.NETWORKS["mainnet"]["passphrase"]},
    )
    monkeypatch.setattr(JSON_RPC, stub)
    result = get_check_type("soroban-rpc").run(make_monitor(type="soroban-rpc"), allow_private=True)
    assert not result.success


def test_soroban_rpc_passphrase_mismatch_fails(monkeypatch):
    stub = _rpc_stub(
        {"sequence": 10, "closeTime": now_iso()},
        {"status": "healthy"},
        {"passphrase": "some-other-network"},
    )
    monkeypatch.setattr(JSON_RPC, stub)
    result = get_check_type("soroban-rpc").run(make_monitor(type="soroban-rpc"), allow_private=True)
    assert not result.success
    assert "passphrase" in result.error.lower()


def test_soroban_rpc_transport_error_fails(monkeypatch):
    def _fake(url, method, params=None, **kwargs):
        return None, "connection refused", 0.0

    monkeypatch.setattr(JSON_RPC, _fake)
    result = get_check_type("soroban-rpc").run(make_monitor(type="soroban-rpc"), allow_private=True)
    assert not result.success


# -- Soroban contract -------------------------------------------------------
def test_soroban_contract_success(monkeypatch):
    def _fake(url, method, params=None, **kwargs):
        if method == "getLatestLedger":
            return {"sequence": 5000}, None, 5.0
        if method == "getEvents":
            assert params["filters"][0]["contractIds"] == [CONTRACT_ID]
            return {"events": [{"id": "1"}], "latestLedger": 5000}, None, 5.0
        raise AssertionError(method)

    monkeypatch.setattr(JSON_RPC, _fake)
    monitor = make_monitor(type="soroban-contract", type_config={"contract_id": CONTRACT_ID})
    result = get_check_type("soroban-contract").run(monitor, allow_private=True)
    assert result.success
    assert result.detail["events_found"] == 1


def test_soroban_contract_expect_events_fails_when_empty(monkeypatch):
    def _fake(url, method, params=None, **kwargs):
        if method == "getLatestLedger":
            return {"sequence": 5000}, None, 5.0
        return {"events": [], "latestLedger": 5000}, None, 5.0

    monkeypatch.setattr(JSON_RPC, _fake)
    monitor = make_monitor(
        type="soroban-contract",
        type_config={"contract_id": CONTRACT_ID, "expect_events": True},
    )
    result = get_check_type("soroban-contract").run(monitor, allow_private=True)
    assert not result.success
    assert "no events" in result.error.lower()


# -- Account / asset --------------------------------------------------------
def test_account_success(monkeypatch):
    data = {
        "balances": [{"asset_type": "native", "balance": "50.0000000"}],
        "sequence": "12",
        "subentry_count": 0,
    }
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, data))
    monitor = make_monitor(type="stellar-account", type_config={"account_id": ACCOUNT_ID})
    result = get_check_type("stellar-account").run(monitor, allow_private=True)
    assert result.success
    assert result.detail["native_balance"] == 50.0


def test_account_below_minimum_fails(monkeypatch):
    data = {"balances": [{"asset_type": "native", "balance": "5.0"}]}
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, data))
    monitor = make_monitor(
        type="stellar-account",
        type_config={"account_id": ACCOUNT_ID, "min_xlm_balance": 10},
    )
    result = get_check_type("stellar-account").run(monitor, allow_private=True)
    assert not result.success


def test_account_not_found(monkeypatch):
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(404, None))
    monitor = make_monitor(type="stellar-account", type_config={"account_id": ACCOUNT_ID})
    result = get_check_type("stellar-account").run(monitor, allow_private=True)
    assert not result.success
    assert "not found" in result.error.lower()


def test_asset_success(monkeypatch):
    data = {"_embedded": {"records": [{"amount": "1000.0", "num_accounts": 5}]}}
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, data))
    monitor = make_monitor(
        type="stellar-asset",
        type_config={"asset_code": "usdc", "asset_issuer": ISSUER_ID},
    )
    result = get_check_type("stellar-asset").run(monitor, allow_private=True)
    assert result.success
    assert result.detail["asset_code"] == "USDC"


# -- validation -------------------------------------------------------------
def test_validate_horizon_config(app):
    cleaned = validate_monitor_payload(
        {
            "name": "Stellar",
            "url": "https://horizon.stellar.org",
            "type": "stellar-horizon",
            "type_config": {"network": "testnet"},
        },
        app.config,
    )
    assert cleaned["type"] == "stellar-horizon"
    assert cleaned["type_config"]["network"] == "testnet"
    assert cleaned["type_config"]["max_ledger_lag_seconds"] == 30


def test_validate_rejects_bad_network(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "x",
                "url": "https://h.example.com",
                "type": "stellar-horizon",
                "type_config": {"network": "regtest"},
            },
            app.config,
        )


def test_validate_rejects_bad_contract_id(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "x",
                "url": "https://rpc.example.com",
                "type": "soroban-contract",
                "type_config": {"contract_id": "nope"},
            },
            app.config,
        )


def test_validate_rejects_bad_account_id(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "x",
                "url": "https://h.example.com",
                "type": "stellar-account",
                "type_config": {"account_id": "nope"},
            },
            app.config,
        )


def test_api_creates_stellar_monitor(client, api_headers):
    response = client.post(
        "/api/monitors",
        json={
            "name": "Stellar Horizon",
            "url": "https://horizon-testnet.stellar.org",
            "type": "stellar-horizon",
            "type_config": {"network": "testnet"},
            "interval_seconds": 60,
        },
        headers=api_headers,
    )
    assert response.status_code == 201
    body = response.get_json()
    assert body["type"] == "stellar-horizon"
    assert body["type_config"]["network"] == "testnet"


# -- Anchor (SEP-24 / SEP-31) ----------------------------------------------
def _anchor_monitor(**overrides):
    values = {
        "type": "stellar-anchor",
        "url": "https://anchor.example.com",
        "timeout_seconds": 5,
        "type_config": {},
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _anchor_stub(
    *,
    toml=STELLAR_TOML,
    toml_code=200,
    sep24=SEP24_INFO,
    sep24_code=200,
    sep31=SEP31_INFO,
    sep31_code=200,
    calls=None,
):
    calls = calls if calls is not None else []

    def request_text(url, **kwargs):
        calls.append({"kind": "text", "url": url, **kwargs})
        return toml_code, toml, 4.0

    def request_json(url, **kwargs):
        calls.append({"kind": "json", "url": url, **kwargs})
        if url.endswith("/sep24/info"):
            return sep24_code, sep24, 5.0
        if url.endswith("/sep31/info"):
            return sep31_code, sep31, 6.0
        raise AssertionError(f"unexpected URL {url}")

    return request_text, request_json


def test_anchor_sep24_and_sep31_success(monkeypatch):
    calls = []
    request_text, request_json = _anchor_stub(calls=calls)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    monitor = _anchor_monitor(
        type_config={
            "services": "both",
            "asset_code": "usdc",
            "require_deposit": True,
            "require_withdraw": True,
            "required_fields": ["min_amount", "max_amount"],
        }
    )
    result = get_check_type("stellar-anchor").run(monitor, allow_private=True)

    assert result.success
    assert result.detail["services"]["sep24"]["url"] == "https://anchor.example.com/sep24"
    assert result.detail["assets"]["sep24"]["USDC"] == {
        "deposit": True,
        "withdraw": True,
    }
    assert result.detail["assets"]["sep31"]["USDC"]["receive"] is True
    assert calls[0]["url"].endswith("/.well-known/stellar.toml")
    assert all(call["require_https"] is True for call in calls)


def test_anchor_auto_uses_only_advertised_services(monkeypatch):
    calls = []
    request_text, request_json = _anchor_stub(toml=TOML_SEP24_ONLY, calls=calls)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(type_config={"asset_code": "USDC"}), allow_private=True
    )

    assert result.success
    assert "sep24" in result.detail["services"]
    assert "sep31" not in result.detail["services"]
    assert not any(call["kind"] == "json" and "/sep31/" in call["url"] for call in calls)


def test_anchor_missing_transfer_server_fails(monkeypatch):
    request_text, request_json = _anchor_stub(toml=TOML_WITHOUT_SERVERS)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(_anchor_monitor(), allow_private=True)

    assert not result.success
    assert "TRANSFER_SERVER_SEP0024" in result.error


def test_anchor_non_https_home_domain_fails(monkeypatch):
    monkeypatch.setattr(REQUEST_TEXT, _anchor_stub()[0])
    monkeypatch.setattr(REQUEST_JSON, _anchor_stub()[1])

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(url="http://anchor.example.com"), allow_private=True
    )

    assert not result.success
    assert "HTTPS" in result.error


def test_anchor_rejects_http_transfer_server(monkeypatch):
    toml = 'TRANSFER_SERVER_SEP0024 = "http://anchor.example.com/sep24"\n'
    request_text, request_json = _anchor_stub(toml=toml)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(type_config={"services": "sep24"}), allow_private=True
    )

    assert not result.success
    assert "SEP24 server must use HTTPS" in result.error


def test_anchor_private_host_is_blocked(monkeypatch):
    def blocked(_hostname, _allow_private=False):
        raise ValidationError("Target host resolves to a non-public address")

    monkeypatch.setattr(ANCHOR_PUBLIC_HOST, blocked)
    monkeypatch.setattr(REQUEST_TEXT, _anchor_stub()[0])
    monkeypatch.setattr(REQUEST_JSON, _anchor_stub()[1])

    result = get_check_type("stellar-anchor").run(_anchor_monitor(), allow_private=False)

    assert not result.success
    assert "non-public" in result.error


def test_anchor_malformed_toml_fails(monkeypatch):
    request_text, request_json = _anchor_stub(toml=TOML_INVALID)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(_anchor_monitor(), allow_private=True)

    assert not result.success
    assert "invalid stellar.toml" in result.error


def test_anchor_info_http_error_fails(monkeypatch):
    request_text, request_json = _anchor_stub(sep24_code=503, sep24=None)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(type_config={"services": "sep24"}), allow_private=True
    )

    assert not result.success
    assert "HTTP 503" in result.error


def test_anchor_disabled_deposit_asset_fails(monkeypatch):
    request_text, request_json = _anchor_stub(sep24=SEP24_DISABLED)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(
            type_config={
                "services": "sep24",
                "asset_code": "USDC",
                "require_deposit": True,
            }
        ),
        allow_private=True,
    )

    assert not result.success
    assert "deposit disabled" in result.error


def test_anchor_disabled_asset_fails_without_flags(monkeypatch):
    request_text, request_json = _anchor_stub(sep24=SEP24_DISABLED)
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(type_config={"services": "sep24", "asset_code": "USDC"}),
        allow_private=True,
    )

    assert not result.success
    assert "disabled on SEP24" in result.error


def test_anchor_missing_required_fields_fails(monkeypatch):
    request_text, request_json = _anchor_stub()
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(
            type_config={
                "services": "sep31",
                "asset_code": "USDC",
                "required_fields": ["fee_fixed"],
            }
        ),
        allow_private=True,
    )

    assert not result.success
    assert "missing fields: fee_fixed" in result.error


def test_anchor_asset_not_offered_fails(monkeypatch):
    request_text, request_json = _anchor_stub()
    monkeypatch.setattr(REQUEST_TEXT, request_text)
    monkeypatch.setattr(REQUEST_JSON, request_json)

    result = get_check_type("stellar-anchor").run(
        _anchor_monitor(type_config={"services": "sep24", "asset_code": "EURC"}),
        allow_private=True,
    )

    assert not result.success
    assert "not offered" in result.error


def test_validate_anchor_config(app):
    cleaned = validate_monitor_payload(
        {
            "name": "Anchor",
            "url": "https://anchor.example.com",
            "type": "stellar-anchor",
            "type_config": {
                "network": "testnet",
                "services": "both",
                "asset_code": "usdc",
                "require_deposit": "true",
                "require_withdraw": "true",
                "required_fields": ["min_amount", "min_amount", " max_amount "],
            },
        },
        app.config,
    )

    config = cleaned["type_config"]
    assert cleaned["type"] == "stellar-anchor"
    assert config["services"] == "both"
    assert config["asset_code"] == "USDC"
    assert config["require_deposit"] is True
    assert config["require_withdraw"] is True
    assert config["required_fields"] == ["min_amount", "max_amount"]


def test_validate_anchor_rejects_bad_services(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "x",
                "url": "https://anchor.example.com",
                "type": "stellar-anchor",
                "type_config": {"services": "sep99"},
            },
            app.config,
        )


def test_validate_anchor_rejects_bad_asset_code(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "x",
                "url": "https://anchor.example.com",
                "type": "stellar-anchor",
                "type_config": {"asset_code": "USD-C"},
            },
            app.config,
        )


def test_validate_anchor_rejects_withdraw_with_sep31(app):
    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "x",
                "url": "https://anchor.example.com",
                "type": "stellar-anchor",
                "type_config": {"services": "sep31", "require_withdraw": True},
            },
            app.config,
        )


# -- SEP-10 Web Authentication (Issue #200) ---------------------------------
def _make_sep10_challenge(
    *,
    network: str = "testnet",
    client_account: str = ACCOUNT_ID,
    timeout: int = 300,
):
    from stellar_sdk import Keypair
    from stellar_sdk.sep.stellar_web_authentication import build_challenge_transaction

    server_kp = Keypair.random()
    passphrase = common.NETWORKS[network]["passphrase"]
    tx_xdr = build_challenge_transaction(
        server_secret=server_kp.secret,
        client_account_id=client_account,
        home_domain="anchor.example.com",
        web_auth_domain="auth.anchor.example.com",
        network_passphrase=passphrase,
        timeout=timeout,
    )
    return server_kp.public_key, tx_xdr, passphrase


def test_sep10_challenge_success(monkeypatch):
    server_pub, tx_xdr, passphrase = _make_sep10_challenge(network="testnet")
    seen_urls = []

    def _fake(url, *args, **kwargs):
        seen_urls.append(url)
        assert kwargs.get("require_https") is True
        return 200, {"transaction": tx_xdr, "network_passphrase": passphrase}, 8.0

    monkeypatch.setattr(REQUEST_JSON, _fake)
    monitor = make_monitor(
        type="stellar-sep10",
        url="https://anchor.example.com",
        type_config={
            "network": "testnet",
            "endpoint_path": "/auth",
            "account_id": ACCOUNT_ID,
            "signing_key": server_pub,
            "home_domain": "anchor.example.com",
        },
    )
    result = get_check_type("stellar-sep10").run(monitor, allow_private=True)
    assert result.success
    assert seen_urls == [
        f"https://anchor.example.com/auth?account={ACCOUNT_ID}&home_domain=anchor.example.com"
    ]
    assert result.detail["server_account"] == server_pub
    assert result.detail["signatures_count"] == 1
    assert result.detail["time_bounds_valid"] is True


def test_sep10_discover_toml_success(monkeypatch):
    server_pub, tx_xdr, passphrase = _make_sep10_challenge(network="testnet")
    toml_body = (
        'WEB_AUTH_ENDPOINT = "https://auth.anchor.example.com/sep10"\n'
        f'SIGNING_KEY = "{server_pub}"\n'
    )
    monkeypatch.setattr(REQUEST_TEXT, lambda url, **kw: (200, toml_body, 3.0))
    monkeypatch.setattr(
        REQUEST_JSON,
        lambda url, **kw: (200, {"transaction": tx_xdr, "network_passphrase": passphrase}, 5.0),
    )
    monitor = make_monitor(
        type="stellar-sep10",
        url="https://anchor.example.com",
        type_config={"network": "testnet", "discover_toml": True},
    )
    result = get_check_type("stellar-sep10").run(monitor, allow_private=True)
    assert result.success
    assert result.detail["auth_endpoint"] == "https://auth.anchor.example.com/sep10"
    assert result.detail["server_account"] == server_pub


def test_sep10_invalid_responses_fail(monkeypatch):
    server_pub, tx_xdr, _ = _make_sep10_challenge(network="testnet")
    monitor = make_monitor(
        type="stellar-sep10",
        url="https://anchor.example.com/auth",
        type_config={"network": "testnet", "account_id": ACCOUNT_ID},
    )

    # 1. Missing transaction field
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, {"network_passphrase": "x"}))
    missing = get_check_type("stellar-sep10").run(monitor, allow_private=True)
    assert not missing.success
    assert "transaction" in missing.error.lower()

    # 2. Malformed XDR
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(200, {"transaction": "not-valid-xdr"}))
    bad_xdr = get_check_type("stellar-sep10").run(monitor, allow_private=True)
    assert not bad_xdr.success
    assert "xdr" in bad_xdr.error.lower()

    # 3. Network passphrase mismatch
    monkeypatch.setattr(
        REQUEST_JSON,
        fake_request_json(
            200,
            {"transaction": tx_xdr, "network_passphrase": common.NETWORKS["mainnet"]["passphrase"]},
        ),
    )
    wrong_net = get_check_type("stellar-sep10").run(monitor, allow_private=True)
    assert not wrong_net.success
    assert "passphrase" in wrong_net.error.lower()

    # 4. Plain HTTP rejected
    http_mon = make_monitor(type="stellar-sep10", url="http://anchor.example.com/auth")
    plain_http = get_check_type("stellar-sep10").run(http_mon, allow_private=True)
    assert not plain_http.success
    assert "https" in plain_http.error.lower()

    # 5. HTTP 500 error
    monkeypatch.setattr(REQUEST_JSON, fake_request_json(500, {"error": "boom"}))
    err_500 = get_check_type("stellar-sep10").run(monitor, allow_private=True)
    assert not err_500.success
    assert "500" in err_500.error

    # 6. Wrong signing_key mismatch
    monkeypatch.setattr(
        REQUEST_JSON,
        fake_request_json(
            200,
            {"transaction": tx_xdr, "network_passphrase": common.NETWORKS["testnet"]["passphrase"]},
        ),
    )
    wrong_signer_mon = make_monitor(
        type="stellar-sep10",
        url="https://anchor.example.com/auth",
        type_config={"network": "testnet", "signing_key": ISSUER_ID},
    )
    wrong_signer = get_check_type("stellar-sep10").run(wrong_signer_mon, allow_private=True)
    assert not wrong_signer.success
    assert server_pub in wrong_signer.error


def test_validate_sep10_config(app):
    cleaned = validate_monitor_payload(
        {
            "name": "SEP-10",
            "url": "https://anchor.example.com",
            "type": "stellar-sep10",
            "type_config": {
                "network": "testnet",
                "endpoint_path": "auth",
                "account_id": ACCOUNT_ID,
            },
        },
        app.config,
    )
    assert cleaned["type"] == "stellar-sep10"
    assert cleaned["type_config"]["endpoint_path"] == "/auth"

    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "Bad",
                "url": "https://anchor.example.com",
                "type": "stellar-sep10",
                "type_config": {"account_id": "not-a-g-key"},
            },
            app.config,
        )

    with pytest.raises(ValidationError):
        validate_monitor_payload(
            {
                "name": "Bad",
                "url": "https://anchor.example.com",
                "type": "stellar-sep10",
                "type_config": {"endpoint_path": "https://evil.example.com/auth"},
            },
            app.config,
        )

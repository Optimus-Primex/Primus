"""Soroban RPC check type.

Calls a Soroban RPC node's ``getHealth`` / ``getLatestLedger`` / ``getNetwork``
JSON-RPC methods and verifies the node is healthy, ingesting recent ledgers and
(optionally) serving the expected network.

Supports multi-provider failover via ``type_config.rpc_urls``: providers are
tried in order with ``monitor.url`` as the fallback, and the check succeeds as
soon as any provider is healthy.
"""

from __future__ import annotations

from ...validators import ValidationError, validate_url
from .. import _http_json
from ..base import DEFAULT_USER_AGENT, CheckResult, CheckType, truncate
from . import common

MAX_RPC_URLS = 10


def _normalise_rpc_urls(raw, *, allow_private: bool = False) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValidationError("rpc_urls must be a list of HTTP(S) URLs")
    if len(raw) > MAX_RPC_URLS:
        raise ValidationError(f"rpc_urls must contain at most {MAX_RPC_URLS} URLs")

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        url = validate_url(item, allow_private=allow_private, resolve=False)
        if url not in seen:
            seen.add(url)
            cleaned.append(url)
    return cleaned


def _provider_candidates(monitor_url: str | None, rpc_urls: list[str]) -> list[str]:
    """Return ordered provider URLs from ``rpc_urls`` with ``monitor_url`` as fallback."""

    candidates: list[str] = []
    seen: set[str] = set()
    for url in rpc_urls:
        text = str(url or "").strip()
        if text and text not in seen:
            seen.add(text)
            candidates.append(text)
    fallback = str(monitor_url or "").strip()
    if fallback and fallback not in seen:
        candidates.append(fallback)
    return candidates


class SorobanRpcCheck(CheckType):
    slug = "soroban-rpc"
    label = "Soroban RPC"
    description = "Check a Soroban RPC node's health and latest ledger."
    requires_url = True
    default_config = {
        "network": common.DEFAULT_NETWORK,
        "max_ledger_lag_seconds": common.DEFAULT_MAX_LEDGER_LAG,
        "verify_passphrase": True,
        "rpc_urls": [],
    }

    def validate_config(self, config=None, app_config=None) -> dict:
        cleaned = dict(self.default_config)
        cleaned.update(config or {})
        cleaned["network"] = common.normalise_network(cleaned.get("network"))
        cleaned["max_ledger_lag_seconds"] = common.validate_max_lag(
            cleaned.get("max_ledger_lag_seconds")
        )
        cleaned["verify_passphrase"] = bool(cleaned.get("verify_passphrase", True))
        allow_private = bool(
            app_config and app_config.get("PRIMUS_ALLOW_PRIVATE_TARGETS", False)
        )
        cleaned["rpc_urls"] = _normalise_rpc_urls(
            cleaned.get("rpc_urls"), allow_private=allow_private
        )
        return cleaned

    def _check_provider(
        self,
        url: str,
        *,
        network: str,
        max_lag: int,
        verify_passphrase: bool,
        timeout: int,
        allow_private: bool,
        user_agent: str,
    ) -> CheckResult:
        def call(method):
            return _http_json.json_rpc(
                url,
                method,
                timeout=timeout,
                user_agent=user_agent,
                allow_private=allow_private,
            )

        latest, error, latency = call("getLatestLedger")
        if error is not None:
            return CheckResult(False, None, None, truncate(error), {"provider": url})
        if not isinstance(latest, dict):
            return CheckResult(
                False, None, latency, "RPC getLatestLedger returned no data", {"provider": url}
            )

        sequence = latest.get("sequence")
        lag = common.ledger_lag_seconds(latest.get("closeTime") or latest.get("close_time"))
        detail = {
            "network": network,
            "provider": url,
            "latest_ledger": sequence,
            "protocol_version": latest.get("protocolVersion"),
            "ledger_lag_seconds": lag,
        }

        health, _, _ = call("getHealth")
        if isinstance(health, dict):
            detail["health"] = health.get("status")
            if health.get("status") not in (None, "healthy"):
                return CheckResult(
                    False,
                    None,
                    latency,
                    truncate(f"RPC unhealthy: {health.get('status')}"),
                    detail,
                )

        if verify_passphrase:
            network_info, net_error, _ = call("getNetwork")
            if net_error is not None:
                return CheckResult(False, None, latency, truncate(net_error), detail)
            passphrase = (network_info or {}).get("passphrase")
            expected = common.NETWORKS[network]["passphrase"]
            if passphrase and passphrase != expected:
                return CheckResult(
                    False,
                    None,
                    latency,
                    "Network passphrase does not match configured network",
                    detail,
                )

        if lag is not None and lag > max_lag:
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"Ledger lag {lag:.0f}s exceeds {max_lag}s (ledger {sequence})"),
                detail,
            )
        return CheckResult(True, None, latency, detail=detail)

    def run(self, monitor, *, allow_private=False, user_agent=DEFAULT_USER_AGENT):
        config = {**self.default_config, **(monitor.type_config or {})}
        network = common.normalise_network(config.get("network"))
        max_lag = common.validate_max_lag(
            config.get("max_ledger_lag_seconds", common.DEFAULT_MAX_LEDGER_LAG)
        )
        verify_passphrase = bool(config.get("verify_passphrase", True))
        raw_urls = config.get("rpc_urls")
        rpc_urls = raw_urls if isinstance(raw_urls, list) else []
        candidates = _provider_candidates(monitor.url, rpc_urls)
        if not candidates:
            return CheckResult(False, None, None, "No Soroban RPC URL configured")

        timeout = monitor.timeout_seconds
        failed_providers: list[dict[str, str | None]] = []
        last_result: CheckResult | None = None

        for provider_url in candidates:
            result = self._check_provider(
                provider_url,
                network=network,
                max_lag=max_lag,
                verify_passphrase=verify_passphrase,
                timeout=timeout,
                allow_private=allow_private,
                user_agent=user_agent,
            )
            if result.success:
                detail = dict(result.detail or {})
                detail["provider"] = provider_url
                detail["providers_tried"] = len(failed_providers) + 1
                if failed_providers:
                    detail["failed_providers"] = failed_providers
                return CheckResult(True, None, result.latency_ms, detail=detail)

            failed_providers.append({"url": provider_url, "error": result.error})
            last_result = result

        if last_result is None:
            return CheckResult(False, None, None, "No Soroban RPC URL configured")
        detail = dict(last_result.detail or {})
        detail["providers_tried"] = len(failed_providers)
        if len(candidates) > 1:
            detail["failed_providers"] = failed_providers
            summary = "; ".join(
                f"{item['url']}: {item['error'] or 'failed'}" for item in failed_providers
            )
            error_msg = truncate(f"All {len(candidates)} RPC providers failed ({summary})")
        else:
            error_msg = last_result.error

        return CheckResult(False, None, last_result.latency_ms, error_msg, detail)

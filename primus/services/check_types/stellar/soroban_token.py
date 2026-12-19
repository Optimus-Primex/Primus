"""SEP-41 / Stellar Asset Contract (SAC) token balance check type.

Simulates the standard SEP-41 ``balance(id: Address) -> i128`` read-only call
against a Soroban RPC endpoint so teams can monitor treasury token balances
and alert when they drop below ``min_balance``.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from ...validators import ValidationError
from .. import _http_json
from ..base import DEFAULT_USER_AGENT, CheckResult, CheckType, truncate
from . import common

#: Zero-sequence synthetic source account used strictly for read-only simulation.
SIMULATION_SOURCE_ACCOUNT = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"
DEFAULT_DECIMALS = 7
MAX_DECIMALS = 18


def _parse_non_negative_decimal(value, field: str) -> Decimal:
    if isinstance(value, bool):
        raise ValidationError(f"{field} must be a non-negative number")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(f"{field} must be a non-negative number") from None
    if not dec.is_finite() or dec < 0:
        raise ValidationError(f"{field} must be a non-negative number")
    return dec


def _build_balance_simulation_tx(contract_id: str, account_id: str, network: str) -> str:
    """Build an unsigned SEP-41 ``balance(account_id)`` invocation transaction."""

    from stellar_sdk import Account, Address, TransactionBuilder

    passphrase = common.NETWORKS[network]["passphrase"]
    tx = (
        TransactionBuilder(
            source_account=Account(SIMULATION_SOURCE_ACCOUNT, 0),
            network_passphrase=passphrase,
            base_fee=100,
        )
        .append_invoke_contract_function_op(
            contract_id=contract_id,
            function_name="balance",
            parameters=[Address(account_id).to_xdr_sc_val()],
        )
        .set_timeout(30)
        .build()
    )
    return tx.to_xdr()


class SorobanTokenBalanceCheck(CheckType):
    slug = "soroban-token-balance"
    label = "Soroban Token Balance (SEP-41 / SAC)"
    description = "Monitor a SEP-41 / SAC token balance via Soroban RPC."
    requires_url = True
    default_config = {
        "network": common.DEFAULT_NETWORK,
        "contract_id": "",
        "account_id": "",
        "min_balance": 0,
        "decimals": DEFAULT_DECIMALS,
    }

    def validate_config(self, config=None, app_config=None) -> dict:
        cleaned = dict(self.default_config)
        cleaned.update(config or {})
        cleaned["network"] = common.normalise_network(cleaned.get("network"))

        contract_id = str(cleaned.get("contract_id") or "").strip()
        if not common.is_contract_id(contract_id):
            raise ValidationError("contract_id must be a Soroban contract id (C...)")
        cleaned["contract_id"] = contract_id

        account_id = str(cleaned.get("account_id") or "").strip()
        if not (common.is_account_id(account_id) or common.is_contract_id(account_id)):
            raise ValidationError("account_id must be a Stellar account (G...) or contract (C...) id")
        cleaned["account_id"] = account_id

        raw_decimals = cleaned.get("decimals", DEFAULT_DECIMALS)
        if isinstance(raw_decimals, bool):
            raise ValidationError(f"decimals must be an integer between 0 and {MAX_DECIMALS}")
        try:
            decimals = int(raw_decimals)
        except (TypeError, ValueError):
            raise ValidationError(f"decimals must be an integer between 0 and {MAX_DECIMALS}") from None
        if not 0 <= decimals <= MAX_DECIMALS:
            raise ValidationError(f"decimals must be between 0 and {MAX_DECIMALS}")
        cleaned["decimals"] = decimals

        min_bal = _parse_non_negative_decimal(cleaned.get("min_balance", 0), "min_balance")
        cleaned["min_balance"] = str(min_bal) if min_bal != int(min_bal) else int(min_bal)
        return cleaned

    def run(self, monitor, *, allow_private=False, user_agent=DEFAULT_USER_AGENT):
        from stellar_sdk import scval, xdr

        config = {**self.default_config, **(monitor.type_config or {})}
        contract_id = str(config.get("contract_id") or "").strip()
        if not common.is_contract_id(contract_id):
            return CheckResult(False, None, None, "contract_id is not configured")

        account_id = str(config.get("account_id") or "").strip()
        if not (common.is_account_id(account_id) or common.is_contract_id(account_id)):
            return CheckResult(False, None, None, "account_id is not configured")

        network = str(config.get("network") or common.DEFAULT_NETWORK).strip().lower()
        if network not in common.NETWORKS:
            return CheckResult(False, None, None, f"unknown network: {network}")

        decimals = int(config.get("decimals", DEFAULT_DECIMALS))
        try:
            min_balance = _parse_non_negative_decimal(config.get("min_balance", 0), "min_balance")
        except ValidationError as exc:
            return CheckResult(False, None, None, truncate(str(exc)))

        try:
            tx_xdr = _build_balance_simulation_tx(contract_id, account_id, network)
        except Exception as exc:
            return CheckResult(False, None, None, truncate(f"invalid balance simulation: {exc}"))

        result, error, latency = _http_json.json_rpc(
            monitor.url,
            "simulateTransaction",
            {"transaction": tx_xdr},
            timeout=monitor.timeout_seconds,
            user_agent=user_agent,
            allow_private=allow_private,
        )
        if error is not None:
            return CheckResult(False, None, latency or None, truncate(error))

        if not isinstance(result, dict):
            return CheckResult(False, None, latency, "RPC simulateTransaction returned invalid body")

        detail = {
            "network": network,
            "contract_id": contract_id,
            "account_id": account_id,
            "decimals": decimals,
            "latest_ledger": result.get("latestLedger"),
        }

        if result.get("error"):
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"Simulation error: {result['error']}"),
                detail,
            )

        sim_results = result.get("results")
        if not isinstance(sim_results, list) or not sim_results:
            return CheckResult(
                False,
                None,
                latency,
                "RPC simulateTransaction returned no balance result",
                detail,
            )

        retval_xdr = sim_results[0].get("xdr") if isinstance(sim_results[0], dict) else None
        if not isinstance(retval_xdr, str) or not retval_xdr:
            return CheckResult(
                False,
                None,
                latency,
                "RPC simulateTransaction result missing xdr",
                detail,
            )

        try:
            raw_balance = scval.to_native(xdr.SCVal.from_xdr(retval_xdr))
        except Exception as exc:
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"failed to decode token balance XDR: {exc}"),
                detail,
            )

        if isinstance(raw_balance, bool) or not isinstance(raw_balance, int):
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"unexpected non-integer balance returned: {raw_balance!r}"),
                detail,
            )

        scale = Decimal(10) ** decimals
        formatted_balance = Decimal(raw_balance) / scale
        detail["raw_balance"] = raw_balance
        detail["balance"] = format(formatted_balance.normalize(), "f")
        detail["min_balance"] = format(min_balance.normalize(), "f")

        if formatted_balance < min_balance:
            return CheckResult(
                False,
                None,
                latency,
                truncate(
                    f"Token balance {detail['balance']} is below minimum {detail['min_balance']}"
                ),
                detail,
            )

        return CheckResult(True, None, latency, detail=detail)

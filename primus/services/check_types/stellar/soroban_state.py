"""Soroban smart-contract read-only state check type.

Reads contract state via Soroban RPC using either:

1. **Contract data lookup** (``getLedgerEntries``) — given a ``storage_key``
   (plus ``durability``: ``persistent``, ``temporary``, or ``instance``) or a
   raw base64 ``ledger_key`` XDR.
2. **Read-only view call** (``simulateTransaction``) — given a
   ``function_name`` (and optional ``function_args``).

Optionally asserts the decoded on-chain value matches ``expected_value``.
"""

from __future__ import annotations

import re

from ...validators import ValidationError
from .. import _http_json
from ..base import DEFAULT_USER_AGENT, CheckResult, CheckType, truncate
from . import common

#: Zero-sequence synthetic source account used strictly for read-only simulation.
SIMULATION_SOURCE_ACCOUNT = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF"

DURABILITIES = ("persistent", "temporary", "instance")
_FUNCTION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _normalise_native(value):
    """Convert ``stellar_sdk.scval.to_native`` outputs into JSON-safe values."""

    from stellar_sdk import Address

    if isinstance(value, Address):
        return value.address
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, list):
        return [_normalise_native(item) for item in value]
    if isinstance(value, tuple):
        return [_normalise_native(item) for item in value]
    if isinstance(value, dict):
        return {str(_normalise_native(k)): _normalise_native(v) for k, v in value.items()}
    return value


def _encode_arg(arg):
    """Encode a plain JSON config argument into a Soroban ``SCVal``."""

    from stellar_sdk import Address, scval

    if isinstance(arg, dict) and "type" in arg and "value" in arg:
        kind = str(arg["type"]).strip().lower()
        val = arg["value"]
        if kind == "symbol":
            return scval.to_symbol(str(val))
        if kind == "string":
            return scval.to_string(str(val))
        if kind == "address":
            return Address(str(val)).to_xdr_sc_val()
        if kind == "bool":
            if not isinstance(val, bool):
                raise ValidationError("bool function_arg value must be a boolean")
            return scval.to_bool(val)
        if kind == "u32":
            return scval.to_uint32(int(val))
        if kind == "i32":
            return scval.to_int32(int(val))
        if kind == "u64":
            return scval.to_uint64(int(val))
        if kind == "i64":
            return scval.to_int64(int(val))
        if kind == "u128":
            return scval.to_uint128(int(val))
        if kind == "i128":
            return scval.to_int128(int(val))
        raise ValidationError(f"unsupported function_arg type: {kind!r}")

    if isinstance(arg, bool):
        return scval.to_bool(arg)
    if isinstance(arg, int):
        return scval.to_int128(arg)
    if isinstance(arg, str):
        if common.is_account_id(arg) or common.is_contract_id(arg):
            return Address(arg).to_xdr_sc_val()
        return scval.to_symbol(arg)
    raise ValidationError(
        "function_args items must be strings, integers, booleans, or {type, value} objects"
    )


def _build_contract_data_key_xdr(contract_id: str, storage_key: str, durability: str) -> str:
    """Build a base64-encoded ``LedgerKey`` XDR for a contract data entry."""

    from stellar_sdk import Address, scval, xdr

    sc_address = Address(contract_id).to_xdr_sc_address()
    if durability == "instance":
        key_val = xdr.SCVal(xdr.SCValType.SCV_LEDGER_KEY_CONTRACT_INSTANCE)
        dur = xdr.ContractDataDurability.PERSISTENT
    else:
        key_val = scval.to_symbol(storage_key)
        dur = (
            xdr.ContractDataDurability.TEMPORARY
            if durability == "temporary"
            else xdr.ContractDataDurability.PERSISTENT
        )

    ledger_key = xdr.LedgerKey(
        type=xdr.LedgerEntryType.CONTRACT_DATA,
        contract_data=xdr.LedgerKeyContractData(
            contract=sc_address,
            key=key_val,
            durability=dur,
        ),
    )
    return ledger_key.to_xdr()


def _build_simulation_tx_xdr(
    contract_id: str,
    function_name: str,
    function_args: list,
    network: str,
) -> str:
    """Build an unsigned ``InvokeHostFunction`` transaction envelope for simulation."""

    from stellar_sdk import Account, TransactionBuilder

    passphrase = common.NETWORKS[network]["passphrase"]
    params = [_encode_arg(arg) for arg in function_args]
    tx = (
        TransactionBuilder(
            source_account=Account(SIMULATION_SOURCE_ACCOUNT, 0),
            network_passphrase=passphrase,
            base_fee=100,
        )
        .append_invoke_contract_function_op(
            contract_id=contract_id,
            function_name=function_name,
            parameters=params,
        )
        .set_timeout(30)
        .build()
    )
    return tx.to_xdr()


def _decode_contract_entry(entry_xdr: str, *, durability: str, storage_key: str):
    """Decode a ``LedgerEntryData`` XDR returned by ``getLedgerEntries``."""

    from stellar_sdk import scval, xdr

    entry_data = xdr.LedgerEntryData.from_xdr(entry_xdr)
    if entry_data.type != xdr.LedgerEntryType.CONTRACT_DATA or entry_data.contract_data is None:
        raise ValueError("ledger entry is not a CONTRACT_DATA entry")

    val = entry_data.contract_data.val
    if durability == "instance" and val.type == xdr.SCValType.SCV_CONTRACT_INSTANCE:
        raw_storage = val.instance.storage if val.instance and val.instance.storage else None
        storage = raw_storage.sc_map if raw_storage is not None else []
        entries = {
            str(_normalise_native(scval.to_native(item.key))): _normalise_native(
                scval.to_native(item.val)
            )
            for item in storage
        }
        if storage_key:
            if storage_key not in entries:
                raise KeyError(storage_key)
            return entries[storage_key]
        return entries

    return _normalise_native(scval.to_native(val))


def _values_match(actual, expected) -> bool:
    """Strict equality that does not conflate ``bool`` with ``int``."""

    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _values_match(a, b) for a, b in zip(actual, expected, strict=True)
        )
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _values_match(actual[k], expected[k]) for k in actual
        )
    return actual == expected


class SorobanContractStateCheck(CheckType):
    slug = "soroban-contract-state"
    label = "Soroban Contract State"
    description = "Read Soroban contract state via getLedgerEntries or simulateTransaction."
    requires_url = True
    default_config = {
        "network": common.DEFAULT_NETWORK,
        "contract_id": "",
        "function_name": "",
        "function_args": [],
        "ledger_key": "",
        "storage_key": "",
        "durability": "persistent",
        "expected_value": None,
    }

    def validate_config(self, config=None, app_config=None) -> dict:
        from stellar_sdk import xdr

        cleaned = dict(self.default_config)
        cleaned.update(config or {})
        cleaned["network"] = common.normalise_network(cleaned.get("network"))

        contract_id = str(cleaned.get("contract_id") or "").strip()
        if not common.is_contract_id(contract_id):
            raise ValidationError("contract_id must be a Soroban contract id (C...)")
        cleaned["contract_id"] = contract_id

        function_name = str(cleaned.get("function_name") or "").strip()
        ledger_key = str(cleaned.get("ledger_key") or "").strip()
        storage_key = str(cleaned.get("storage_key") or "").strip()

        targets = [bool(function_name), bool(ledger_key), bool(storage_key)]
        if sum(targets) != 1:
            raise ValidationError(
                "specify exactly one of function_name, ledger_key, or storage_key"
            )

        if function_name and not _FUNCTION_NAME_RE.match(function_name):
            raise ValidationError("function_name must be a valid Soroban identifier")

        function_args = cleaned.get("function_args")
        if function_args is None:
            function_args = []
        if not isinstance(function_args, list):
            raise ValidationError("function_args must be a list")
        for arg in function_args:
            _encode_arg(arg)

        if ledger_key:
            try:
                xdr.LedgerKey.from_xdr(ledger_key)
            except Exception as exc:
                raise ValidationError(f"ledger_key is not valid LedgerKey XDR: {exc}") from None

        durability = str(cleaned.get("durability") or "persistent").strip().lower()
        if durability not in DURABILITIES:
            allowed = ", ".join(DURABILITIES)
            raise ValidationError(f"durability must be one of: {allowed}")

        cleaned["function_name"] = function_name
        cleaned["function_args"] = function_args
        cleaned["ledger_key"] = ledger_key
        cleaned["storage_key"] = storage_key
        cleaned["durability"] = durability
        return cleaned

    def run(self, monitor, *, allow_private=False, user_agent=DEFAULT_USER_AGENT):
        config = {**self.default_config, **(monitor.type_config or {})}
        contract_id = str(config.get("contract_id") or "").strip()
        if not common.is_contract_id(contract_id):
            return CheckResult(False, None, None, "contract_id is not configured")

        network = str(config.get("network") or common.DEFAULT_NETWORK).strip().lower()
        if network not in common.NETWORKS:
            return CheckResult(False, None, None, f"unknown network: {network}")

        function_name = str(config.get("function_name") or "").strip()
        ledger_key = str(config.get("ledger_key") or "").strip()
        storage_key = str(config.get("storage_key") or "").strip()
        durability = str(config.get("durability") or "persistent").strip().lower()
        expected_value = config.get("expected_value")

        if function_name:
            return self._run_view_function(
                monitor,
                contract_id=contract_id,
                network=network,
                function_name=function_name,
                function_args=list(config.get("function_args") or []),
                expected_value=expected_value,
                allow_private=allow_private,
                user_agent=user_agent,
            )

        if ledger_key or storage_key:
            return self._run_ledger_entry(
                monitor,
                contract_id=contract_id,
                network=network,
                ledger_key=ledger_key,
                storage_key=storage_key,
                durability=durability,
                expected_value=expected_value,
                allow_private=allow_private,
                user_agent=user_agent,
            )

        return CheckResult(
            False,
            None,
            None,
            "one of function_name, ledger_key, or storage_key must be configured",
        )

    def _run_ledger_entry(
        self,
        monitor,
        *,
        contract_id: str,
        network: str,
        ledger_key: str,
        storage_key: str,
        durability: str,
        expected_value,
        allow_private: bool,
        user_agent: str,
    ) -> CheckResult:
        try:
            key_xdr = (
                ledger_key
                if ledger_key
                else _build_contract_data_key_xdr(contract_id, storage_key, durability)
            )
        except Exception as exc:
            return CheckResult(False, None, None, truncate(f"invalid ledger key: {exc}"))

        result, error, latency = _http_json.json_rpc(
            monitor.url,
            "getLedgerEntries",
            {"keys": [key_xdr]},
            timeout=monitor.timeout_seconds,
            user_agent=user_agent,
            allow_private=allow_private,
        )
        if error is not None:
            return CheckResult(False, None, latency or None, truncate(error))

        entries = (result or {}).get("entries") if isinstance(result, dict) else None
        latest_ledger = (result or {}).get("latestLedger") if isinstance(result, dict) else None
        detail = {
            "network": network,
            "contract_id": contract_id,
            "mode": "ledger_key",
            "durability": durability,
            "latest_ledger": latest_ledger,
        }
        if storage_key:
            detail["storage_key"] = storage_key

        if not isinstance(entries, list) or not entries:
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"Contract state entry not found for {contract_id}"),
                detail,
            )

        entry_xdr = entries[0].get("xdr") if isinstance(entries[0], dict) else None
        if not isinstance(entry_xdr, str) or not entry_xdr:
            return CheckResult(
                False,
                None,
                latency,
                "RPC getLedgerEntries returned an entry without xdr",
                detail,
            )

        try:
            actual = _decode_contract_entry(
                entry_xdr,
                durability=durability if not ledger_key else "persistent",
                storage_key=storage_key,
            )
        except KeyError:
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"Instance storage key {storage_key!r} not found for {contract_id}"),
                detail,
            )
        except Exception as exc:
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"failed to decode contract data XDR: {exc}"),
                detail,
            )

        detail["value"] = actual
        if expected_value is not None:
            detail["expected_value"] = expected_value
            if not _values_match(actual, expected_value):
                return CheckResult(
                    False,
                    None,
                    latency,
                    truncate(
                        f"Contract state mismatch: expected {expected_value!r}, got {actual!r}"
                    ),
                    detail,
                )

        return CheckResult(True, None, latency, detail=detail)

    def _run_view_function(
        self,
        monitor,
        *,
        contract_id: str,
        network: str,
        function_name: str,
        function_args: list,
        expected_value,
        allow_private: bool,
        user_agent: str,
    ) -> CheckResult:
        from stellar_sdk import scval, xdr

        try:
            tx_xdr = _build_simulation_tx_xdr(contract_id, function_name, function_args, network)
        except Exception as exc:
            return CheckResult(False, None, None, truncate(f"invalid simulation call: {exc}"))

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

        latest_ledger = result.get("latestLedger")
        detail = {
            "network": network,
            "contract_id": contract_id,
            "mode": "view_function",
            "function_name": function_name,
            "latest_ledger": latest_ledger,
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
                "RPC simulateTransaction returned no results",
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
            actual = _normalise_native(scval.to_native(xdr.SCVal.from_xdr(retval_xdr)))
        except Exception as exc:
            return CheckResult(
                False,
                None,
                latency,
                truncate(f"failed to decode return value XDR: {exc}"),
                detail,
            )

        detail["value"] = actual
        if expected_value is not None:
            detail["expected_value"] = expected_value
            if not _values_match(actual, expected_value):
                return CheckResult(
                    False,
                    None,
                    latency,
                    truncate(
                        f"Contract state mismatch: expected {expected_value!r}, got {actual!r}"
                    ),
                    detail,
                )

        return CheckResult(True, None, latency, detail=detail)

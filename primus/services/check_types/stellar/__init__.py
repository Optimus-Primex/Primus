"""Stellar / Soroban check types.

Registered on package import via :func:`register_stellar_types`.
"""

from __future__ import annotations

from .account import StellarAccountCheck, StellarAssetCheck
from .anchor import StellarAnchorCheck
from .horizon import StellarHorizonCheck
from .soroban_contract import SorobanContractCheck
from .soroban_rpc import SorobanRpcCheck
from .soroban_state import SorobanContractStateCheck


def register_stellar_types(register) -> None:
    """Register every built-in Stellar/Soroban check type."""

    register(StellarHorizonCheck())
    register(SorobanRpcCheck())
    register(SorobanContractCheck())
    register(SorobanContractStateCheck())
    register(StellarAccountCheck())
    register(StellarAssetCheck())
    register(StellarAnchorCheck())


__all__ = [
    "SorobanContractCheck",
    "SorobanContractStateCheck",
    "SorobanRpcCheck",
    "StellarAccountCheck",
    "StellarAnchorCheck",
    "StellarAssetCheck",
    "StellarHorizonCheck",
    "register_stellar_types",
]

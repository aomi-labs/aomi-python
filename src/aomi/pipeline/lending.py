"""Exact Aave V3 supply/withdraw plans for executor-owned lending workflows.

The caller selects a trusted deployment and asset before constructing this plan.
This verifies calldata, not protocol trust, market value, or aggregate exposure.
"""
from dataclasses import dataclass
import re

from aomi.pipeline.models import Build


def _address(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        raise ValueError("Expected an EVM address")
    return value.lower()


def _word(address: str) -> str:
    return _address(address)[2:].rjust(64, "0")


@dataclass(frozen=True)
class LendingPlan:
    chain_id: int
    pool: str
    asset: str
    wallet: str
    amount: int
    action: str

    def __post_init__(self):
        for name in ("pool", "asset", "wallet"):
            object.__setattr__(self, name, _address(getattr(self, name)))
        if isinstance(self.amount, bool) or not isinstance(self.amount, int) or not 0 < self.amount < 2**256 - 1:
            raise ValueError("Lending amount must be a positive bounded integer")
        if isinstance(self.chain_id, bool) or not isinstance(self.chain_id, int) or self.chain_id <= 0:
            raise ValueError("Expected a positive chain ID")
        if self.action not in ("supply", "withdraw"):
            raise ValueError("Expected supply or withdraw")

    def calls(self) -> list[dict]:
        amount = f"{self.amount:064x}"
        if self.action == "supply":
            encoded = [
                (self.asset, "095ea7b3" + _word(self.pool) + amount),
                (self.pool, "617ba037" + _word(self.asset) + amount + _word(self.wallet) + "0" * 64),
            ]
        else:
            encoded = [(self.pool, "69328dec" + _word(self.asset) + amount + _word(self.wallet))]
        return [{
            "chain_id": self.chain_id, "to": target, "value": "0",
            "data": {"signature": "", "args": [], "raw": "0x" + data},
            "description": f"Aave V3 {self.action}",
        } for target, data in encoded]

    def verify(self, build: Build) -> None:
        """Reject substitutions, extra authority and changed amounts before commit."""
        expected = self.calls()
        if build.chain != "evm" or len(build.actions) != len(expected):
            raise ValueError("Lending build contains unexpected actions")
        for actual, intended in zip(build.actions, expected):
            if actual.get("chain_id") != self.chain_id:
                raise ValueError("Lending build changed chain")
            if _address(actual.get("from")) != self.wallet:
                raise ValueError("Lending build changed signing wallet")
            if _address(actual.get("to")) != intended["to"]:
                raise ValueError("Lending build changed target")
            value = actual.get("value")
            if value not in (None, "0", "0x0", "0x00", 0) or isinstance(value, bool):
                raise ValueError("Lending build must not spend native value")
            data = actual.get("data")
            if not isinstance(data, str) or data.lower() != intended["data"]["raw"]:
                raise ValueError("Lending build changed calldata or approval authority")

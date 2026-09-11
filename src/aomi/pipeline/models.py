"""Read-only wrappers over the Pipeline API's JSON.

Every wrapper keeps the server JSON in ``raw``. The Build in particular must be posted back
unchanged: its ``digest`` seals ``actions`` and ``origin``, so the client never
re-serializes a Build from typed fields.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ChainKind = Literal["evm", "svm"]
CommitKind = Literal["confirmed", "pending_approval", "aa_sign_request", "unknown"]


@dataclass(frozen=True)
class Entry:
    name: str
    kind: str
    href: str

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Entry":
        return cls(name=str(raw.get("name", "")), kind=str(raw.get("kind", "")), href=str(raw.get("href", "")))


@dataclass(frozen=True)
class Directory:
    kind: str
    path: str
    entries: list[Entry]
    next: str | None
    name: str | None
    description: str | None
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Directory":
        return cls(
            kind=str(raw.get("kind", "")),
            path=str(raw.get("path", "")),
            entries=[Entry.from_json(e) for e in raw.get("entries") or []],
            next=raw.get("next") or None,
            name=raw.get("name"),
            description=raw.get("description"),
            raw=raw,
        )

    def names(self) -> list[str]:
        return [e.name for e in self.entries]


@dataclass(frozen=True)
class OperationDescriptor:
    name: str
    description: str | None
    method: str
    href: str
    input_schema: dict[str, Any]
    supports_async: bool | None
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "OperationDescriptor":
        return cls(
            name=str(raw.get("name", "")),
            description=raw.get("description"),
            method=str(raw.get("method", "POST")),
            href=str(raw.get("href", "")),
            input_schema=raw.get("inputSchema") or raw.get("input_schema") or {},
            supports_async=raw.get("supportsAsync"),
            raw=raw,
        )

    @property
    def required_args(self) -> list[str]:
        return [str(a) for a in self.input_schema.get("required") or []]

    @property
    def properties(self) -> dict[str, Any]:
        return self.input_schema.get("properties") or {}


@dataclass(frozen=True)
class GasEstimate:
    units: str | None
    price_wei: str | None
    native_cost: str | None

    @classmethod
    def from_json(cls, raw: dict[str, Any] | None) -> "GasEstimate | None":
        if not raw:
            return None
        return cls(
            units=_opt_str(raw.get("units")),
            price_wei=_opt_str(raw.get("priceWei")),
            native_cost=_opt_str(raw.get("nativeCost")),
        )


@dataclass(frozen=True)
class BalanceChange:
    account: str | None
    asset: str | None
    amount: str | None
    direction: str | None
    symbol: str | None
    decimals: int | None
    chain_id: int | None
    cluster: str | None
    standard: str | None = None
    name: str | None = None
    token_id: str | None = None
    counterparty: str | None = None
    step: int | None = None

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "BalanceChange":
        return cls(
            account=raw.get("account"),
            asset=raw.get("asset"),
            amount=_opt_str(raw.get("amount")),
            direction=raw.get("direction"),
            symbol=raw.get("symbol"),
            decimals=raw.get("decimals"),
            chain_id=raw.get("chainId"),
            cluster=raw.get("cluster"),
            standard=raw.get("standard"),
            name=raw.get("name"),
            token_id=_opt_str(raw.get("tokenId")),
            counterparty=raw.get("counterparty"),
            step=raw.get("step"),
        )


@dataclass(frozen=True)
class ApprovalChange:
    """Approval authority observed in simulation; absence is not a zero allowance."""

    account: str | None
    spender: str | None
    asset: str | None
    kind: str | None
    amount: str | None
    approved: bool | None
    unlimited: bool | None
    token_id: str | None
    standard: str | None
    symbol: str | None
    name: str | None
    decimals: int | None
    chain_id: int | None
    step: int | None

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "ApprovalChange":
        return cls(
            account=raw.get("account"), spender=raw.get("spender"),
            asset=raw.get("asset"), kind=raw.get("kind"),
            amount=_opt_str(raw.get("amount")), approved=raw.get("approved"),
            unlimited=raw.get("unlimited"), token_id=_opt_str(raw.get("tokenId")),
            standard=raw.get("standard"), symbol=raw.get("symbol"),
            name=raw.get("name"), decimals=raw.get("decimals"),
            chain_id=raw.get("chainId"), step=raw.get("step"),
        )


@dataclass(frozen=True)
class Simulation:
    status: str
    approvals: list[ApprovalChange]
    balance_changes: list[BalanceChange]
    fees: list[dict[str, Any]]
    warnings: list[str]
    guards: list[dict[str, Any]]
    gas: GasEstimate | None
    logs: list[dict[str, Any]]
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Simulation":
        return cls(
            status=str(raw.get("status", "")),
            approvals=[ApprovalChange.from_json(a) for a in raw.get("approvals") or []],
            balance_changes=[BalanceChange.from_json(b) for b in raw.get("balanceChanges") or []],
            fees=list(raw.get("fees") or []),
            warnings=[str(w) for w in raw.get("warnings") or []],
            guards=list(raw.get("guards") or []),
            gas=GasEstimate.from_json(raw.get("gas")),
            logs=list(raw.get("logs") or []),
            raw=raw,
        )

    @property
    def passed(self) -> bool:
        return self.status == "passed"


@dataclass(frozen=True)
class Build:
    """A staged or simulated Build. ``raw`` is the exact server JSON and is what gets posted back."""

    raw: dict[str, Any] = field(repr=False)
    chain: ChainKind = "evm"

    @property
    def version(self) -> int:
        return int(self.raw.get("version", 0))

    @property
    def status(self) -> str:
        return str(self.raw.get("status", ""))

    @property
    def is_simulated(self) -> bool:
        return self.status == "simulated"

    @property
    def digest(self) -> str:
        return str(self.raw.get("digest", ""))

    @property
    def actions(self) -> list[dict[str, Any]]:
        return list(self.raw.get("actions") or [])

    @property
    def origin(self) -> dict[str, Any]:
        return dict(self.raw.get("origin") or {})

    @property
    def expires_at(self) -> int | None:
        value = self.raw.get("expiresAt")
        return int(value) if value is not None else None

    @property
    def summary(self) -> dict[str, Any] | None:
        s = self.raw.get("summary")
        return s if isinstance(s, dict) else None

    @property
    def simulation(self) -> Simulation | None:
        s = self.raw.get("simulation")
        return Simulation.from_json(s) if isinstance(s, dict) else None

    @property
    def simulation_passed(self) -> bool:
        sim = self.simulation
        return bool(sim and sim.passed)

    @property
    def from_address(self) -> str | None:
        """The signing account: EVM ``from``, or the SVM payer of the first instruction/transaction."""
        for action in self.actions:
            if not isinstance(action, dict):
                continue
            sender = action.get("from")
            if sender:
                return str(sender)
            for key in ("instruction", "transaction"):
                inner = action.get(key)
                if isinstance(inner, dict):
                    for field_name in ("from", "payer", "fee_payer", "feePayer"):
                        if inner.get(field_name):
                            return str(inner[field_name])
        return None

    @property
    def action_summaries(self) -> list[dict[str, Any]]:
        """One flat, JSON-safe dict per action for either chain family."""
        out: list[dict[str, Any]] = []
        for action in self.actions:
            if not isinstance(action, dict):
                continue
            inner = action.get("instruction") or action.get("transaction")
            if isinstance(inner, dict):  # SVM: {lane, id, instruction|transaction}
                out.append(
                    {
                        "lane": action.get("lane"),
                        "id": action.get("id"),
                        "cluster": inner.get("cluster"),
                        "payer": inner.get("payer") or inner.get("fee_payer") or inner.get("feePayer"),
                        "program_id": inner.get("program_id") or inner.get("programId"),
                        "kind": inner.get("kind"),
                        "description": inner.get("description"),
                        "pending_id": inner.get("pending_ix_id") or inner.get("pending_tx_id"),
                    }
                )
            else:  # EVM: AssembledEvmTx
                out.append(
                    {
                        "chain_id": action.get("chain_id", action.get("chainId")),
                        "from": action.get("from"),
                        "to": action.get("to"),
                        "value": action.get("value"),
                        "label": action.get("label"),
                        "kind": action.get("kind"),
                        "protocol": action.get("protocol"),
                        "pending_id": action.get("pending_tx_id", action.get("pendingTxId")),
                    }
                )
        return out

    @property
    def chain_ids(self) -> set[int]:
        ids: set[int] = set()
        for action in self.actions:
            cid = action.get("chain_id") or action.get("chainId")
            if cid is not None:
                ids.add(int(cid))
        return ids

    def to_json(self) -> dict[str, Any]:
        return self.raw

    @classmethod
    def from_json(cls, raw: dict[str, Any], chain: ChainKind = "evm") -> "Build":
        return cls(raw=raw, chain=chain)


@dataclass(frozen=True)
class OperationResult:
    result: Any
    evm_build: Build | None
    svm_build: Build | None
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "OperationResult":
        evm = raw.get("evmBuild")
        svm = raw.get("svmBuild")
        return cls(
            result=raw.get("result"),
            evm_build=Build.from_json(evm, "evm") if isinstance(evm, dict) else None,
            svm_build=Build.from_json(svm, "svm") if isinstance(svm, dict) else None,
            raw=raw,
        )

    @property
    def build(self) -> Build | None:
        return self.evm_build or self.svm_build


@dataclass(frozen=True)
class CommitOutcome:
    """The normalized result of a commit.

    The top-level ``status`` is always ``committed``; the real outcome is the tool result's own
    ``status``: ``confirmed`` (kernel-signed, ``tx_hashes`` filled), ``pending_approval``
    (a wallet must sign ``tx_ids``), or ``aa_sign_request`` (account-abstraction owner sign).
    """

    kind: CommitKind
    tx_hashes: list[str]
    tx_ids: list[int]
    digest: str
    status: str
    result: Any
    results: list[Any]
    requests: list[Any]
    raw: dict[str, Any] = field(repr=False)

    @property
    def confirmed(self) -> bool:
        return self.kind == "confirmed" and bool(self.tx_hashes)

    @property
    def awaiting_wallet(self) -> bool:
        return self.kind in ("pending_approval", "aa_sign_request")

    @classmethod
    def from_response(cls, body: dict[str, Any]) -> "CommitOutcome":
        result = body.get("result")
        results = list(body.get("results") or [])
        candidates: list[Any] = [result] if result is not None else results
        kind: CommitKind = "unknown"
        hashes: list[str] = []
        ids: list[int] = []
        for item in candidates:
            payload = _unwrap_result(item)
            if not isinstance(payload, dict):
                continue
            status = str(payload.get("status") or "")
            if status in ("confirmed", "pending_approval", "aa_sign_request"):
                if kind == "unknown" or status != "confirmed":
                    kind = status  # type: ignore[assignment]
            hashes.extend(_hashes_of(payload))
            for tx_id in payload.get("tx_ids") or payload.get("txIds") or []:
                try:
                    ids.append(int(tx_id))
                except (TypeError, ValueError):
                    continue
        return cls(
            kind=kind,
            tx_hashes=hashes,
            tx_ids=ids,
            digest=str(body.get("digest", "")),
            status=str(body.get("status", "")),
            result=result,
            results=results,
            requests=list(body.get("requests") or []),
            raw=body,
        )


def _unwrap_result(item: Any) -> Any:
    seen = 0
    while isinstance(item, dict) and "status" not in item and "result" in item and seen < 3:
        item = item["result"]
        seen += 1
    return item


def _hashes_of(payload: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in ("tx_hashes", "txHashes"):
        for h in payload.get(key) or []:
            out.append(str(h))
    for key in ("tx_hash", "txHash", "signature", "transaction_hash"):
        if payload.get(key):
            out.append(str(payload[key]))
    return out


def _opt_str(value: Any) -> str | None:
    return None if value is None else str(value)

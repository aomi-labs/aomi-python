"""Which catalog operations an *external executor* should see and run.

The Pipeline catalog exposes everything the Aomi harness registers for an app, including the
harness's own conversational plumbing (wallet-delegation ceremony, cron, sub-threads, web search)
and the raw stage / simulate / commit primitives. An integration that owns its own lifecycle,
such as a Hummingbot executor, drives those primitives through the ``/evm`` and ``/svm``
lifecycle endpoints and must not hand them to a model as operations. This module is the one
place that classification lives, so every consumer filters the same way.

Classes:

* ``executable`` - builds chain actions (swaps, claims, bridges, protocol calls). Valid as an
  ``operation`` for a build.
* ``read`` - returns state or a quote and stages nothing. Useful for reads, never for a build.
* ``lifecycle`` - stage / simulate / commit / sign primitives the integration drives itself.
* ``harness`` - Aomi chat-harness plumbing that has no meaning outside a conversation.
* ``test`` - fixtures.

Names not listed here are skill-injected protocol operations (``aave_supply`` and friends): they
default to ``executable`` unless their name reads like a query.
"""

from __future__ import annotations

from typing import Literal

OperationClass = Literal["executable", "read", "lifecycle", "harness", "test"]

HARNESS_ONLY: frozenset[str] = frozenset(
    {
        "ask_authorization",
        "get_authorization",
        "revoke_approval",
        "list_skills",
        "schedule_cron",
        "spawn_thread",
        "thread_return",
        "wake_on_condition",
        "brave_search",
    }
)

LIFECYCLE_PRIMITIVES: frozenset[str] = frozenset(
    {
        "evm_stage_tx",
        "evm_commit_txs",
        "evm_commit_message",
        "simulate_batch",
        "sync_chain",
        "encode_and_simulate_multicall",
        "svm_stage_ix",
        "svm_stage_tx",
        "svm_simulate_ix",
        "svm_simulate_tx",
        "svm_commit_ix",
        "svm_commit_tx",
        "svm_sign_data",
        "sanctum_execute_swap",  # takes an already-signed transaction: a commit, not a build
    }
)

TEST_ONLY: frozenset[str] = frozenset({"dummy_echo", "mock_async", "test_tool"})

READ_OPERATIONS: frozenset[str] = frozenset(
    {
        "get_account_info",
        "get_erc20_balance",
        "get_contract",
        "get_time_and_onchain_context",
        "encode_and_call",
        "svm_get_account_info",
        "svm_get_context",
        "svm_get_program",
        "svm_get_token_holdings",
        "resolve_robinhood_stock_token",
        "lifi_get_quote",
        "lifi_get_status",
        "jupiter_get_quote",
        "raydium_get_quote",
    }
)

_READ_PREFIXES = ("get_", "resolve_", "list_", "lookup_", "search_", "read_", "quote_")
_READ_SUFFIXES = ("_get_quote", "_quote", "_status", "_balance", "_info", "_positions", "_rates")

# Display groups for a catalog listing, matched by name prefix. Anything else is "protocol".
GROUPS: tuple[tuple[str, str], ...] = (
    ("call_v4_", "Uniswap V4 swaps"),
    ("lifi_", "LI.FI swaps and bridges"),
    ("debridge_", "deBridge cross-chain orders"),
    ("jupiter_", "Jupiter (Solana) swaps"),
    ("raydium_", "Raydium (Solana) swaps"),
    ("sanctum_", "Sanctum (Solana) LST swaps"),
    ("prepare_lido_", "Lido withdrawals"),
    ("prepare_etherfi_", "ether.fi withdrawals"),
    ("svm_", "Solana reads"),
    ("resolve_robinhood_", "Tokenized stocks"),
    ("get_", "EVM reads"),
    ("encode_and_call", "EVM reads"),
)

SVM_PREFIXES = ("svm_", "jupiter_", "raydium_", "sanctum_", "debridge_")


def classify(name: str) -> OperationClass:
    name = name.strip()
    if name in HARNESS_ONLY:
        return "harness"
    if name in LIFECYCLE_PRIMITIVES:
        return "lifecycle"
    if name in TEST_ONLY:
        return "test"
    if name in READ_OPERATIONS:
        return "read"
    if name.startswith(_READ_PREFIXES) or name.endswith(_READ_SUFFIXES):
        return "read"
    return "executable"


def is_executable(name: str) -> bool:
    """May this operation be the ``operation`` of a build?"""
    return classify(name) == "executable"


def is_visible(name: str) -> bool:
    """Should a model-facing catalog list this operation at all?"""
    return classify(name) in ("executable", "read")


def group_of(name: str) -> str:
    for prefix, label in GROUPS:
        if name.startswith(prefix):
            return label
    return "Protocol operations"


def chain_family_of(name: str) -> Literal["evm", "svm"]:
    return "svm" if name.startswith(SVM_PREFIXES) else "evm"


def reject_reason(name: str) -> str | None:
    """Why an operation cannot be built by an external executor, or ``None`` when it can."""
    kind = classify(name)
    if kind == "executable":
        return None
    if kind == "read":
        return f"'{name}' is a read: it returns state or a quote and stages nothing to commit"
    if kind == "lifecycle":
        return f"'{name}' is a pipeline primitive; the executor drives stage/simulate/commit itself"
    if kind == "harness":
        return f"'{name}' belongs to the Aomi chat harness (authorization, scheduling, threads)"
    return f"'{name}' is a test fixture"

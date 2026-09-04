import pytest

from aomi.pipeline import policy

# The 52 operations the staging `default` app listed on 2026-09-04, classified as the
# integration must see them.
EXECUTABLE = [
    "call_v4_swap",
    "call_v4_exact_out_swap",
    "call_v4_multihop_swap",
    "call_v4_multihop_exact_out_swap",
    "lifi_prepare_swap_tx",
    "lifi_prepare_swap_batch",
    "lifi_prepare_approval_tx",
    "debridge_prepare_order",
    "jupiter_prepare_swap",
    "jupiter_build_swap",
    "raydium_build_swap",
    "sanctum_prepare_swap",
    "prepare_lido_claim",
    "prepare_etherfi_claim",
]
READS = [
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
]
LIFECYCLE = [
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
    "sanctum_execute_swap",
]
HARNESS = [
    "ask_authorization",
    "get_authorization",
    "revoke_approval",
    "list_skills",
    "schedule_cron",
    "spawn_thread",
    "thread_return",
    "wake_on_condition",
    "brave_search",
]
TEST = ["dummy_echo"]


def test_every_staging_operation_is_classified():
    assert len(EXECUTABLE + READS + LIFECYCLE + HARNESS + TEST) == 52


@pytest.mark.parametrize("name", EXECUTABLE)
def test_executable_operations_can_be_built(name):
    assert policy.classify(name) == "executable"
    assert policy.is_executable(name) and policy.is_visible(name)
    assert policy.reject_reason(name) is None


@pytest.mark.parametrize("name", READS)
def test_reads_are_visible_but_not_buildable(name):
    assert policy.classify(name) == "read"
    assert policy.is_visible(name) and not policy.is_executable(name)
    assert "read" in policy.reject_reason(name)


@pytest.mark.parametrize("name", LIFECYCLE)
def test_lifecycle_primitives_are_hidden(name):
    assert policy.classify(name) == "lifecycle"
    assert not policy.is_visible(name)
    assert "primitive" in policy.reject_reason(name)


@pytest.mark.parametrize("name", HARNESS)
def test_harness_plumbing_is_hidden(name):
    assert policy.classify(name) == "harness"
    assert not policy.is_visible(name)
    assert "chat harness" in policy.reject_reason(name)


def test_test_fixtures_are_hidden():
    assert policy.classify("dummy_echo") == "test"
    assert not policy.is_visible("dummy_echo")


def test_unknown_skill_operations_default_to_executable_unless_they_read():
    assert policy.classify("aave_supply") == "executable"
    assert policy.classify("morpho_borrow") == "executable"
    assert policy.classify("aave_get_positions") == "read"
    assert policy.classify("compound_market_info") == "read"
    assert policy.classify("pendle_quote") == "read"


def test_groups_and_chain_family():
    assert policy.group_of("call_v4_swap") == "Uniswap V4 swaps"
    assert policy.group_of("lifi_get_quote") == "LI.FI swaps and bridges"
    assert policy.group_of("aave_supply") == "Protocol operations"
    assert policy.group_of("get_account_info") == "EVM reads"
    assert policy.group_of("encode_and_call") == "EVM reads"
    assert policy.chain_family_of("jupiter_prepare_swap") == "svm"
    assert policy.chain_family_of("svm_get_context") == "svm"
    assert policy.chain_family_of("call_v4_swap") == "evm"

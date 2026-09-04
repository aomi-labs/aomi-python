"""A scripted fake of /v1/pipeline served by aiohttp, plus client fixtures."""

from __future__ import annotations

import copy
import json
from collections import deque
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from aomi.pipeline import PipelineClient

DIGEST = "sha256:" + "ab" * 32
TX_HASH = "0x" + "cd" * 32
WALLET = "0x1111111111111111111111111111111111111111"

STAGED_BUILD: dict[str, Any] = {
    "version": 1,
    "status": "staged",
    "actions": [
        {
            "chain_id": 8453,
            "from": WALLET,
            "to": WALLET,
            "value": "0",
            "gas": None,
            "data": "0x",
            "label": "native transfer",
            "kind": "contract_call",
            "protocol": None,
            "last_batch_status": None,
            "pending_tx_id": 1,
            "current_lifecycle": None,
            "broadcaster": None,
            "fee_outcome": None,
        }
    ],
    "provenance": {
        "app": "default",
        "skills": [],
        "operations": [
            {
                "operation": "/v1/pipeline/apps/default/operations/evm_stage_tx",
                "arguments": {"to": WALLET, "description": "native transfer"},
            }
        ],
    },
    "digest": DIGEST,
}

SIMULATION_PASSED: dict[str, Any] = {
    "status": "passed",
    "balanceChanges": [
        {
            "account": WALLET,
            "asset": "native",
            "amount": "0",
            "direction": "out",
            "symbol": "ETH",
            "decimals": 18,
            "chainId": 8453,
            "cluster": None,
        }
    ],
    "fees": [],
    "warnings": [],
    "guards": [{"name": "balance", "status": "passed", "message": None}],
    "gas": {"units": "21000", "priceWei": "1000000", "nativeCost": "21000000000"},
    "logs": [],
}

SIMULATED_BUILD: dict[str, Any] = {
    **copy.deepcopy(STAGED_BUILD),
    "status": "simulated",
    "simulation": SIMULATION_PASSED,
    "summary": {
        "chain": "evm",
        "actionCount": 1,
        "transactionCount": 1,
        "chains": [8453],
        "contracts": [],
        "simulationPassed": True,
        "warnings": [],
    },
}

COMMIT_CONFIRMED: dict[str, Any] = {
    "status": "committed",
    "digest": DIGEST,
    "result": {"status": "confirmed", "tx_hashes": [TX_HASH]},
    "requests": [],
}
COMMIT_PENDING: dict[str, Any] = {
    "status": "committed",
    "digest": DIGEST,
    "result": {"status": "pending_approval", "tx_ids": [1], "timestamp": "2026-09-04T00:00:00Z"},
    "requests": [{"kind": "wallet_tx_request", "tx_ids": [1]}],
}
COMMIT_AA: dict[str, Any] = {
    "status": "committed",
    "digest": DIGEST,
    "result": {"status": "aa_sign_request", "operationId": "op-1", "chainId": 8453, "signatureCount": 1},
    "requests": [{"kind": "aa_sign_request"}],
}

DESCRIPTOR: dict[str, Any] = {
    "kind": "operation",
    "name": "evm_stage_tx",
    "description": "Stage an EVM transaction",
    "method": "POST",
    "href": "/v1/pipeline/apps/default/operations/evm_stage_tx",
    "inputSchema": {
        "type": "object",
        "properties": {"to": {"type": "string"}, "description": {"type": "string"}, "data": {"type": "object"}},
        "required": ["to", "description", "data"],
    },
    "supportsAsync": False,
}


def _directory(path: str, names: list[str], *, next_href: str | None = None, **extra: Any) -> dict[str, Any]:
    kind = "operation" if "/operations" in path else "directory"
    return {
        "kind": "directory",
        "path": path,
        "entries": [{"name": n, "kind": kind, "href": f"{path}/{n}"} for n in names],
        "next": next_href,
        **extra,
    }


class FakePipeline:
    """Records every request and answers from scripted or default responses."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.scripted: dict[tuple[str, str], deque[tuple[int, Any, dict[str, str] | None]]] = {}
        self.commit_response: dict[str, Any] = COMMIT_CONFIRMED

    # scripting -------------------------------------------------------------
    def respond(self, method: str, path: str, status: int, body: Any, headers: dict[str, str] | None = None) -> None:
        self.scripted.setdefault((method.upper(), path), deque()).append((status, body, headers))

    def fail(self, method: str, path: str, status: int, code: str, message: str = "boom", **extra: Any) -> None:
        self.respond(method, path, status, {"error": {"code": code, "message": message, **extra}})

    def calls(self, method: str, path_prefix: str = "") -> list[dict[str, Any]]:
        return [r for r in self.requests if r["method"] == method and r["path"].startswith(path_prefix)]

    # server ----------------------------------------------------------------
    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        return app

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        text = await request.text()
        try:
            body = json.loads(text) if text else None
        except json.JSONDecodeError:
            body = text
        record = {
            "method": request.method,
            "path": request.path,
            "raw_path": request.raw_path,
            "query": dict(request.query),
            "headers": {k.lower(): v for k, v in request.headers.items()},
            "json": body,
        }
        self.requests.append(record)
        queue = self.scripted.get((request.method, request.path))
        if queue:
            status, payload, headers = queue.popleft()
            hdrs = {"x-request-id": "req-scripted", **(headers or {})}
            if isinstance(payload, (dict, list)):
                return web.json_response(payload, status=status, headers=hdrs)
            return web.Response(text=str(payload), status=status, headers=hdrs)
        return self._default(request, body)

    def _default(self, request: web.Request, body: Any) -> web.StreamResponse:
        path = request.path
        method = request.method
        parts = path.strip("/").split("/")  # ["v1", "pipeline", ...]
        rest = parts[2:]
        hdrs = {"x-request-id": "req-" + str(len(self.requests))}
        limit = request.query.get("limit")
        cursor = request.query.get("cursor")

        def paged(base: str, first: list[str], second: list[str]) -> web.Response:
            if cursor is None:
                nxt = f"{base}?limit={limit or 20}&cursor=catalog-v1.page2"
                return web.json_response(_directory(base, first, next_href=nxt), headers=hdrs)
            return web.json_response(_directory(base, second), headers=hdrs)

        if not rest:
            return web.json_response(_directory("/v1/pipeline", ["core", "evm", "svm", "apps", "skills"]), headers=hdrs)
        head = rest[0]
        if head == "apps":
            if len(rest) == 1:
                return paged("/v1/pipeline/apps", ["default", "uni swap"], ["aave"])
            app = rest[1]
            if len(rest) == 2:
                return web.json_response(_directory(path, ["operations"], name=app, description="an app"), headers=hdrs)
            if len(rest) == 3:
                return paged(path, ["evm_stage_tx", "dummy_echo"], ["get_erc20_balance"])
            op = rest[3]
            if method == "GET":
                return web.json_response({**DESCRIPTOR, "name": op, "href": path}, headers=hdrs)
            payload: dict[str, Any] = {"result": {"echo": (body or {}).get("message")}}
            if op == "evm_stage_tx":
                payload["evmBuild"] = copy.deepcopy(SIMULATED_BUILD)
            return web.json_response(payload, headers=hdrs)
        if head == "skills":
            if len(rest) == 1:
                return paged("/v1/pipeline/skills", ["leveraged-lending"], ["dummy"])
            skill = rest[1]
            if len(rest) == 2:
                return web.json_response(_directory(path, ["SKILL.md", "operations"], name=skill), headers=hdrs)
            if rest[2] == "SKILL.md":
                return web.Response(text=f"# {skill}\n\nDo the thing.", content_type="text/markdown", headers=hdrs)
            if len(rest) == 3:
                return web.json_response(_directory(path, ["dummy_echo"]), headers=hdrs)
            if method == "GET":
                return web.json_response({**DESCRIPTOR, "name": rest[3], "href": path}, headers=hdrs)
            return web.json_response({"result": {"echo": (body or {}).get("message")}}, headers=hdrs)
        if head in ("evm", "svm"):
            if len(rest) == 1:
                return web.json_response(_directory(path, ["build", "stage", "simulate", "commit", "account", "context"]), headers=hdrs)
            action = rest[1]
            if method == "GET":
                return web.json_response({**DESCRIPTOR, "name": action, "href": path}, headers=hdrs)
            if action == "stage":
                return web.json_response(copy.deepcopy(STAGED_BUILD), headers=hdrs)
            if action in ("build", "simulate"):
                return web.json_response(copy.deepcopy(SIMULATED_BUILD), headers=hdrs)
            if action == "commit":
                return web.json_response(copy.deepcopy(self.commit_response), headers=hdrs)
            if action == "context":
                return web.json_response({"result": {"chain_id": 8453, "block_number": 1}}, headers=hdrs)
            if action == "account":
                return web.json_response({"result": {"address": (body or {}).get("address"), "balance_native": "0.5"}}, headers=hdrs)
            if action == "token-holdings":
                return web.json_response({"result": {"holder": WALLET, "balance": "0"}}, headers=hdrs)
            return web.json_response({"result": body}, headers=hdrs)
        if head == "core":
            return web.json_response(_directory(path, []), headers=hdrs)
        return web.json_response(
            {"error": {"code": "pipeline_resource_not_found", "message": f"no {path}"}}, status=404, headers=hdrs
        )


@pytest.fixture
def fake() -> FakePipeline:
    return FakePipeline()


@pytest.fixture
async def server(fake: FakePipeline):
    srv = TestServer(fake.app())
    await srv.start_server()
    try:
        yield srv
    finally:
        await srv.close()


@pytest.fixture
async def client(server: TestServer):
    async with PipelineClient(str(server.make_url("")).rstrip("/"), "test-token", timeout=5) as c:
        yield c

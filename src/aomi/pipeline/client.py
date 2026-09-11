"""Async client for ``/v1/pipeline``.

Wire facts this client encodes:

* GETs need scope ``pipeline:catalog``; POSTs need ``pipeline:execute``; a server-signed commit
  additionally needs ``custody:delegate`` on the bearer.
* Lifecycle bodies are camelCase and reject unknown fields. The Build is posted back verbatim.
* Every POST carries ``idempotency-key``; on ``commit`` it defaults to the Build digest so a
  retry replays the ledger entry instead of committing twice.
* Chain read aliases (``/v1/pipeline/evm/account`` ...) take the flat tool arguments and answer
  ``{"result": ...}``; App and skill operations take the bare arguments and answer
  ``{"result", "evmBuild"?, "svmBuild"?}``.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from typing import Any, AsyncIterator, Awaitable, Callable
from urllib.parse import quote

import aiohttp

from aomi.pipeline.errors import PipelineError
from aomi.pipeline.models import (
    Build,
    ChainKind,
    CommitOutcome,
    Directory,
    Entry,
    OperationDescriptor,
    OperationResult,
)

TokenProvider = str | Callable[[], str] | Callable[[], Awaitable[str]]

PIPELINE = "/v1/pipeline"
APPS_PAGE_MAX = 20
OPERATIONS_PAGE_MAX = 50


def _segment(value: str) -> str:
    return quote(str(value), safe="-_.")


def _idempotency_key() -> str:
    return f"idem_{uuid.uuid4().hex}"


class PipelineClient:
    """Talks to one Aomi origin with one bearer source."""

    STAGING = "https://chat-staging.aomi.dev"
    PROD = "https://chat.aomi.dev"

    def __init__(
        self,
        base_url: str,
        token_provider: TokenProvider,
        *,
        timeout: float = 30.0,
        session: aiohttp.ClientSession | None = None,
        user_agent: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token_provider = token_provider
        self._timeout = timeout
        self._session = session
        self._owns_session = session is None
        self._user_agent = user_agent or "aomi-python"
        self.last_request_id: str | None = None

    # ------------------------------------------------------------------ session

    async def __aenter__(self) -> "PipelineClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    async def close(self) -> None:
        if self._session is not None and self._owns_session and not self._session.closed:
            await self._session.close()
        if self._owns_session:
            self._session = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self._timeout))
            self._owns_session = True
        return self._session

    async def _token(self) -> str:
        provider = self._token_provider
        if isinstance(provider, str):
            token = provider
        else:
            token = provider()
            if inspect.isawaitable(token):
                token = await token
        token = str(token or "").strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise PipelineError(0, "missing_token", "token provider returned an empty bearer")
        return token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        accept: str = "application/json",
        idempotency_key: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        session = await self._get_session()
        url = path if path.startswith("http") else f"{self.base_url}{path}"
        request_id = uuid.uuid4().hex
        headers = {
            "authorization": f"Bearer {await self._token()}",
            "accept": accept,
            "x-request-id": request_id,
            "user-agent": self._user_agent,
        }
        if method == "POST":
            headers["idempotency-key"] = idempotency_key or _idempotency_key()
        if extra_headers:
            headers.update(extra_headers)
        try:
            async with session.request(method, url, json=json_body, params=params, headers=headers) as resp:
                self.last_request_id = resp.headers.get("x-request-id", request_id)
                text = await resp.text()
                if resp.status >= 400:
                    body: Any
                    try:
                        body = json.loads(text) if text else {}
                    except json.JSONDecodeError:
                        body = text
                    raise PipelineError.from_response(resp.status, body, resp.headers, method=method, path=path)
                if "json" in (resp.headers.get("content-type") or "") or accept == "application/json":
                    try:
                        return json.loads(text) if text else None
                    except json.JSONDecodeError:
                        if accept != "application/json":
                            return text
                        raise PipelineError(resp.status, "invalid_json", "response was not JSON", method=method, path=path)
                return text
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise PipelineError.transport(exc, method=method, path=path) from exc

    # ------------------------------------------------------------------ catalog

    async def root(self) -> Directory:
        return Directory.from_json(await self._request("GET", PIPELINE))

    async def chain_directory(self, chain: ChainKind) -> Directory:
        return Directory.from_json(await self._request("GET", f"{PIPELINE}/{chain}"))

    async def list_apps_page(self, *, cursor: str | None = None, limit: int = APPS_PAGE_MAX) -> Directory:
        return await self._page(f"{PIPELINE}/apps", cursor, min(max(limit, 1), APPS_PAGE_MAX))

    async def list_apps(self, *, limit: int = APPS_PAGE_MAX) -> AsyncIterator[Entry]:
        async for entry in self._walk(f"{PIPELINE}/apps", min(max(limit, 1), APPS_PAGE_MAX)):
            yield entry

    async def get_app(self, app: str) -> Directory:
        return Directory.from_json(await self._request("GET", f"{PIPELINE}/apps/{_segment(app)}"))

    async def list_operations_page(
        self, app: str, *, cursor: str | None = None, limit: int = OPERATIONS_PAGE_MAX
    ) -> Directory:
        path = f"{PIPELINE}/apps/{_segment(app)}/operations"
        return await self._page(path, cursor, min(max(limit, 1), OPERATIONS_PAGE_MAX))

    async def list_operations(self, app: str, *, limit: int = OPERATIONS_PAGE_MAX) -> AsyncIterator[Entry]:
        path = f"{PIPELINE}/apps/{_segment(app)}/operations"
        async for entry in self._walk(path, min(max(limit, 1), OPERATIONS_PAGE_MAX)):
            yield entry

    async def describe_operation(self, app: str, operation: str) -> OperationDescriptor:
        path = f"{PIPELINE}/apps/{_segment(app)}/operations/{_segment(operation)}"
        return OperationDescriptor.from_json(await self._request("GET", path))

    async def list_skills_page(self, *, cursor: str | None = None, limit: int = OPERATIONS_PAGE_MAX) -> Directory:
        return await self._page(f"{PIPELINE}/skills", cursor, min(max(limit, 1), OPERATIONS_PAGE_MAX))

    async def list_skills(self, *, limit: int = OPERATIONS_PAGE_MAX) -> AsyncIterator[Entry]:
        async for entry in self._walk(f"{PIPELINE}/skills", min(max(limit, 1), OPERATIONS_PAGE_MAX)):
            yield entry

    async def get_skill(self, skill: str) -> Directory:
        return Directory.from_json(await self._request("GET", f"{PIPELINE}/skills/{_segment(skill)}"))

    async def skill_markdown(self, skill: str) -> str:
        text = await self._request("GET", f"{PIPELINE}/skills/{_segment(skill)}/SKILL.md", accept="text/markdown")
        return text if isinstance(text, str) else json.dumps(text)

    async def list_skill_operations(self, skill: str) -> Directory:
        return Directory.from_json(await self._request("GET", f"{PIPELINE}/skills/{_segment(skill)}/operations"))

    async def describe_skill_operation(self, skill: str, operation: str) -> OperationDescriptor:
        path = f"{PIPELINE}/skills/{_segment(skill)}/operations/{_segment(operation)}"
        return OperationDescriptor.from_json(await self._request("GET", path))

    async def chain_descriptor(self, chain: ChainKind, action: str) -> OperationDescriptor:
        return OperationDescriptor.from_json(await self._request("GET", f"{PIPELINE}/{chain}/{_segment(action)}"))

    async def _page(self, path: str, cursor: str | None, limit: int) -> Directory:
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        return Directory.from_json(await self._request("GET", path, params=params))

    async def _walk(self, path: str, limit: int) -> AsyncIterator[Entry]:
        page = await self._page(path, None, limit)
        while True:
            for entry in page.entries:
                yield entry
            if not page.next:
                return
            page = Directory.from_json(await self._request("GET", page.next))

    # ------------------------------------------------------------------ invoke

    async def invoke(
        self, app: str, operation: str, arguments: dict[str, Any] | None = None, *,
        application_id: int | None = None, platform: str | None = None,
    ) -> OperationResult:
        """Invoke an app operation, binding hosted apps to their registered identity."""
        params: dict[str, Any] = {}
        if application_id is not None:
            if type(application_id) is not int or not 0 < application_id <= 2**63 - 1:
                raise ValueError("application_id must be a positive signed 64-bit integer")
            params["application_id"] = application_id
        if platform is not None:
            params["platform"] = platform
        path = f"{PIPELINE}/apps/{_segment(app)}/operations/{_segment(operation)}"
        return OperationResult.from_json(
            await self._request("POST", path, params=params, json_body=arguments or {})
        )

    async def invoke_skill(
        self, skill: str, operation: str, arguments: dict[str, Any] | None = None
    ) -> OperationResult:
        path = f"{PIPELINE}/skills/{_segment(skill)}/operations/{_segment(operation)}"
        return OperationResult.from_json(await self._request("POST", path, json_body=arguments or {}))

    # ------------------------------------------------------------------ reads

    async def read(self, chain: ChainKind, name: str, arguments: dict[str, Any] | None = None) -> Any:
        body = await self._request("POST", f"{PIPELINE}/{chain}/{_segment(name)}", json_body=arguments or {})
        if isinstance(body, dict) and "result" in body:
            return body["result"]
        return body

    async def evm_account(self, address: str, chain_id: int, **kw: Any) -> Any:
        return await self.read("evm", "account", {"address": address, "chain_id": chain_id, **kw})

    async def evm_context(self, chain_id: int | None = None) -> Any:
        return await self.read("evm", "context", {} if chain_id is None else {"chain_id": chain_id})

    async def evm_token_holdings(
        self, chain_id: int, token_address: str, holder_address: str | None = None, **kw: Any
    ) -> Any:
        args: dict[str, Any] = {"chain_id": chain_id, "token_address": token_address, **kw}
        if holder_address:
            args["holder_address"] = holder_address
        return await self.read("evm", "token-holdings", args)

    async def evm_contract(self, address: str, chain_id: int | None = None, **kw: Any) -> Any:
        args: dict[str, Any] = {"address": address, **kw}
        if chain_id is not None:
            args["chain_id"] = chain_id
        return await self.read("evm", "contract", args)

    async def evm_encode_call(self, **arguments: Any) -> Any:
        return await self.read("evm", "encode-call", arguments)

    async def svm_account(self, **arguments: Any) -> Any:
        return await self.read("svm", "account", arguments)

    async def svm_program(self, **arguments: Any) -> Any:
        return await self.read("svm", "program", arguments)

    async def svm_token_holdings(self, **arguments: Any) -> Any:
        return await self.read("svm", "token-holdings", arguments)

    async def svm_context(self, **arguments: Any) -> Any:
        return await self.read("svm", "context", arguments)

    # ------------------------------------------------------------------ lifecycle

    async def build(
        self,
        chain: ChainKind,
        *,
        app: str | None = None,
        skills: list[str] | None = None,
        operation: str | None = None,
        arguments: dict[str, Any] | None = None,
        operations: list[dict[str, Any]] | None = None,
    ) -> Build:
        if bool(operation) == bool(operations):
            raise ValueError("build() takes exactly one of 'operation' or 'operations'")
        if arguments is not None and not operation:
            raise ValueError("'arguments' requires 'operation'")
        body: dict[str, Any] = {}
        if app:
            body["app"] = app
        if skills:
            body["skills"] = list(skills)
        if operation:
            body["operation"] = operation
            body["arguments"] = arguments or {}
        else:
            body["operations"] = list(operations or [])
        return Build.from_json(await self._request("POST", f"{PIPELINE}/{chain}/build", json_body=body), chain)

    async def stage_evm(
        self, actions: list[dict[str, Any]], *, app: str | None = None, skills: list[str] | None = None
    ) -> Build:
        if not actions:
            raise ValueError("stage_evm() needs at least one action")
        body: dict[str, Any] = {"actions": list(actions)}
        if app:
            body["app"] = app
        if skills:
            body["skills"] = list(skills)
        return Build.from_json(await self._request("POST", f"{PIPELINE}/evm/stage", json_body=body), "evm")

    async def stage_svm(
        self,
        *,
        instructions: list[dict[str, Any]] | None = None,
        transaction: dict[str, Any] | None = None,
        app: str | None = None,
        skills: list[str] | None = None,
    ) -> Build:
        if bool(instructions) == bool(transaction):
            raise ValueError("stage_svm() takes exactly one of 'instructions' or 'transaction'")
        body: dict[str, Any] = (
            {"kind": "instructions", "instructions": list(instructions or [])}
            if instructions
            else {"kind": "transaction", "transaction": dict(transaction or {})}
        )
        if app:
            body["app"] = app
        if skills:
            body["skills"] = list(skills)
        return Build.from_json(await self._request("POST", f"{PIPELINE}/svm/stage", json_body=body), "svm")

    async def simulate(self, build: Build) -> Build:
        path = f"{PIPELINE}/{build.chain}/simulate"
        return Build.from_json(await self._request("POST", path, json_body={"build": build.to_json()}), build.chain)

    async def commit(self, build: Build, *, idempotency_key: str | None = None) -> CommitOutcome:
        if not build.is_simulated:
            raise ValueError("commit() needs a simulated Build; call simulate() first")
        path = f"{PIPELINE}/{build.chain}/commit"
        body = await self._request(
            "POST", path, json_body={"build": build.to_json()}, idempotency_key=idempotency_key or build.digest
        )
        return CommitOutcome.from_response(body)

    async def run_evm(
        self,
        actions: list[dict[str, Any]],
        *,
        app: str | None = None,
        skills: list[str] | None = None,
        commit: bool = True,
    ) -> tuple[Build, CommitOutcome | None]:
        build = await self.simulate(await self.stage_evm(actions, app=app, skills=skills))
        if not commit:
            return build, None
        return build, await self.commit(build)

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def native_transfer(
        to: str, *, chain_id: int, value: str = "0", description: str = "native transfer"
    ) -> dict[str, Any]:
        """An ``evm_stage_tx`` argument map for a plain native-token transfer."""
        return {
            "to": to,
            "description": description,
            "data": {"signature": "", "args": [], "raw": ""},
            "chain_id": int(chain_id),
            "value": str(value),
        }

    @staticmethod
    def contract_call(
        to: str,
        *,
        chain_id: int,
        signature: str,
        args: list[str],
        description: str,
        value: str = "0",
        kind: str | None = None,
        protocol: str | None = None,
    ) -> dict[str, Any]:
        """An ``evm_stage_tx`` argument map for an ABI-encoded contract call."""
        call: dict[str, Any] = {
            "to": to,
            "description": description,
            "data": {"signature": signature, "args": [str(a) for a in args], "raw": ""},
            "chain_id": int(chain_id),
            "value": str(value),
        }
        if kind:
            call["kind"] = kind
        if protocol:
            call["protocol"] = protocol
        return call

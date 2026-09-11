import copy

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from aomi.pipeline import Build, PipelineClient, PipelineError
from tests.conftest import SIMULATED_BUILD


async def test_error_envelope_becomes_pipeline_error(client, fake):
    fake.fail("GET", "/v1/pipeline", 401, "invalid_token", "Authorization failed", requestId="req-1", details={"hint": "x"})
    with pytest.raises(PipelineError) as exc:
        await client.root()
    err = exc.value
    assert err.status == 401 and err.code == "invalid_token" and err.message == "Authorization failed"
    assert err.request_id == "req-1" and err.details == {"hint": "x"}
    assert err.method == "GET" and err.path == "/v1/pipeline"
    assert not err.retryable
    assert "invalid_token" in str(err) and "req-1" in str(err)


async def test_backend_code_is_lifted_from_details(client, fake):
    fake.fail(
        "POST",
        "/v1/pipeline/evm/commit",
        422,
        "backend_rejected",
        "",
        details={"error": {"code": "pipeline_build_rejected", "message": "digest mismatch"}},
    )
    with pytest.raises(PipelineError) as exc:
        await client.commit(Build.from_json(copy.deepcopy(SIMULATED_BUILD)))
    assert exc.value.backend_code == "pipeline_build_rejected"
    assert exc.value.message == "digest mismatch"
    assert exc.value.is_build_rejected and not exc.value.retryable


async def test_409_session_busy_is_retryable_contention(client, fake):
    fake.fail("POST", "/v1/pipeline/evm/commit", 409, "session_busy", "busy")
    with pytest.raises(PipelineError) as exc:
        await client.commit(Build.from_json(copy.deepcopy(SIMULATED_BUILD)))
    assert not exc.value.is_stale_build and exc.value.retryable


@pytest.mark.parametrize("code", ["operation_in_flight", "session_busy"])
def test_admission_contention_does_not_require_rebuilding(code):
    error = PipelineError(409, code, "busy")
    assert error.retryable
    assert not error.is_stale_build


def test_other_conflicts_are_not_automatically_retried():
    error = PipelineError(409, "idempotency_conflict", "different request")
    assert not error.retryable


async def test_request_id_falls_back_to_response_header(client, fake):
    fake.respond("GET", "/v1/pipeline", 500, {"error": {"code": "internal", "message": "x"}}, {"x-request-id": "hdr-9"})
    with pytest.raises(PipelineError) as exc:
        await client.root()
    assert exc.value.request_id == "hdr-9"
    assert exc.value.retryable


@pytest.mark.parametrize(
    "status,expected",
    [(0, True), (400, False), (401, False), (403, False), (404, False), (408, True), (409, False), (422, False), (429, True), (500, True), (502, True), (503, True), (504, True)],
)
def test_retryable_matrix(status, expected):
    assert PipelineError(status, "c", "m").retryable is expected


async def test_non_json_error_body_still_raises_pipeline_error(client, fake):
    fake.respond("GET", "/v1/pipeline", 502, "<html>bad gateway</html>")
    with pytest.raises(PipelineError) as exc:
        await client.root()
    assert exc.value.status == 502 and exc.value.code == "http_error"
    assert "bad gateway" in exc.value.message


async def test_string_error_field_is_tolerated(client, fake):
    fake.respond("GET", "/v1/pipeline", 400, {"error": "plain text error"})
    with pytest.raises(PipelineError) as exc:
        await client.root()
    assert exc.value.code == "plain text error"


async def test_timeout_raises_transport_error():
    async def slow(_request):
        import asyncio

        await asyncio.sleep(1)
        return web.json_response({})

    app = web.Application()
    app.router.add_get("/v1/pipeline", slow)
    server = TestServer(app)
    await server.start_server()
    try:
        async with PipelineClient(str(server.make_url("")).rstrip("/"), "t", timeout=0.05) as c:
            with pytest.raises(PipelineError) as exc:
                await c.root()
            assert exc.value.status == 0 and exc.value.code == "transport" and exc.value.retryable
    finally:
        await server.close()


async def test_connection_refused_is_transport_error():
    async with PipelineClient("http://127.0.0.1:1", "t", timeout=1) as c:
        with pytest.raises(PipelineError) as exc:
            await c.root()
    assert exc.value.code == "transport"


async def test_empty_token_is_refused_before_sending(server, fake):
    async with PipelineClient(str(server.make_url("")).rstrip("/"), "") as c:
        with pytest.raises(PipelineError) as exc:
            await c.root()
    assert exc.value.code == "missing_token" and fake.requests == []


async def test_last_request_id_is_recorded(client, fake):
    await client.root()
    assert client.last_request_id == fake.requests[-1]["headers"]["x-request-id"] or client.last_request_id.startswith("req-")


async def test_backend_code_is_lifted_from_a_string_details_error(client, fake):
    fake.fail("POST", "/v1/pipeline/evm/commit", 422, "backend_rejected", "backend rejected", details={"error": "pipeline_commit_failed"})
    with pytest.raises(PipelineError) as exc:
        await client.commit(Build.from_json(copy.deepcopy(SIMULATED_BUILD)))
    assert exc.value.backend_code == "pipeline_commit_failed"

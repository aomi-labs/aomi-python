from aomi.pipeline import PipelineClient


async def test_root_directory_lists_five_entries(client: PipelineClient):
    root = await client.root()
    assert root.kind == "directory"
    assert root.names() == ["core", "evm", "svm", "apps", "skills"]


async def test_list_apps_follows_next_cursor_until_exhausted(client, fake):
    names = [e.name async for e in client.list_apps()]
    assert names == ["default", "uni swap", "aave"]
    calls = fake.calls("GET", "/v1/pipeline/apps")
    assert [c["query"] for c in calls] == [{"limit": "20"}, {"limit": "20", "cursor": "catalog-v1.page2"}]


async def test_list_apps_page_clamps_limit(client, fake):
    await client.list_apps_page(limit=500)
    assert fake.calls("GET", "/v1/pipeline/apps")[0]["query"]["limit"] == "20"


async def test_list_operations_pages_at_50(client, fake):
    ops = [e.name async for e in client.list_operations("default", limit=999)]
    assert ops == ["evm_stage_tx", "dummy_echo", "get_erc20_balance"]
    assert fake.calls("GET", "/v1/pipeline/apps/default/operations")[0]["query"]["limit"] == "50"


async def test_describe_operation_maps_camel_case_descriptor(client):
    d = await client.describe_operation("default", "evm_stage_tx")
    assert d.name == "evm_stage_tx"
    assert d.method == "POST"
    assert d.required_args == ["to", "description", "data"]
    assert set(d.properties) == {"to", "description", "data"}
    assert d.supports_async is False


async def test_get_app_and_skill_directories_carry_name(client):
    app = await client.get_app("default")
    assert app.name == "default" and app.description == "an app"
    skill = await client.get_skill("dummy")
    assert skill.name == "dummy" and "SKILL.md" in skill.names()


async def test_skill_markdown_sends_text_markdown_accept_and_returns_text(client, fake):
    text = await client.skill_markdown("leveraged-lending")
    assert text.startswith("# leveraged-lending")
    call = fake.calls("GET", "/v1/pipeline/skills/leveraged-lending/SKILL.md")[0]
    assert call["headers"]["accept"] == "text/markdown"


async def test_list_skills_and_skill_operations(client):
    skills = [e.name async for e in client.list_skills()]
    assert skills == ["leveraged-lending", "dummy"]
    ops = await client.list_skill_operations("dummy")
    assert ops.names() == ["dummy_echo"]
    d = await client.describe_skill_operation("dummy", "dummy_echo")
    assert d.name == "dummy_echo"


async def test_path_segments_are_percent_encoded(client, fake):
    await client.describe_operation("uni swap", "op/with slash")
    assert fake.requests[-1]["raw_path"] == "/v1/pipeline/apps/uni%20swap/operations/op%2Fwith%20slash"


async def test_chain_descriptor(client):
    d = await client.chain_descriptor("evm", "stage")
    assert d.name == "stage"


async def test_every_request_carries_bearer_and_request_id(client, fake):
    await client.root()
    headers = fake.requests[-1]["headers"]
    assert headers["authorization"] == "Bearer test-token"
    assert len(headers["x-request-id"]) == 32
    assert "idempotency-key" not in headers

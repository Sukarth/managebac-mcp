from mcp.client import Client

from managebac_mcp.server import mcp

EXPECTED = {
    "managebac_status",
    "managebac_setup",
    "get_profile",
    "list_classes",
    "get_class",
    "get_class_activity",
    "get_class_members",
    "list_tasks",
    "get_class_tasks",
    "get_task",
    "get_grades",
    "get_calendar",
    "get_timetable",
    "list_notifications",
    "get_notification",
    "list_files",
    "read_file",
    "download_file",
    "list_units",
    "get_unit",
    "list_discussions",
    "get_discussion",
    "list_groups",
    "get_cas",
    "get_cas_experience",
    "get_ib_core",
    "search",
    "read_page",
}


async def test_tools_registered_with_annotations():
    async with Client(mcp) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) >= EXPECTED
    for name, tool in tools.items():
        assert tool.description, name
        if name not in ("managebac_setup", "download_file"):
            assert tool.annotations and tool.annotations.read_only_hint, name


async def test_status_without_credentials(monkeypatch):
    for var in (
        "MANAGEBAC_URL",
        "MANAGEBAC_SCHOOL",
        "MANAGEBAC_SCHOOL_CODE",
        "MANAGEBAC_EMAIL",
        "MANAGEBAC_USERNAME",
        "MANAGEBAC_PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("managebac_mcp.credentials.load_stored_account", lambda: None)
    async with Client(mcp) as client:
        res = await client.call_tool("managebac_status", {})
    text = "".join(getattr(c, "text", "") for c in res.content)
    assert '"signed_in": false' in text and "managebac-mcp login" in text

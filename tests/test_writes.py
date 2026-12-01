import json
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from bs4 import BeautifulSoup
from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from managebac_mcp import forms
from managebac_mcp.client import Credentials, ManageBacClient
from managebac_mcp.errors import ManageBacError
from managebac_mcp.service import ManageBac
from managebac_mcp.write_tools import Confirmations, register_write_tools
from managebac_mcp.writes import to_html

BASE = "https://example.managebac.com"
LOGIN_PAGE = '<form action="/sessions" method="post"><input name="authenticity_token" value="t0"></form>'
EVENT_FORM = """<html><head><meta name="csrf-token" content="meta-tok"></head><body><main>
<form id="new_event" action="https://example.managebac.com/student/events?modal=true" data-remote="true" method="post">
<input type="text" name="event[name]">
<input type="text" name="event[location]"><input type="hidden" name="event[location_kind]" value="offline">
<textarea name="event[notes]">
</textarea>
<input type="text" name="event[start_at]" value="December 1, 2026">
<input type="hidden" name="event[start_at(1i)]" value="2026"><input type="hidden" name="event[start_at(2i)]" value="12">
<input type="hidden" name="event[start_at(3i)]" value="1">
<select name="event[start_at(4i)]"><option value="09" selected>09 AM</option><option value="10">10 AM</option></select>
<select name="event[start_at(5i)]"><option value="00">00</option><option value="30">30</option></select>
<select name="event[duration]"><option value="1800">30 minutes</option><option value="3600">1 hour</option></select>
<select name="event[duration]" disabled><option value="86400">1 day</option></select>
<input type="hidden" name="event[all_day]" value="0"><input type="checkbox" name="event[all_day]" value="1">
<input type="submit" name="commit" value="Add Event">
</form></main></body></html>"""


def test_form_defaults_and_set_field():
    soup = BeautifulSoup(EVENT_FORM, "html.parser")
    form = forms.find_form(soup, "/student/events")
    fields = forms.form_defaults(form)
    assert ("event[start_at(4i)]", "09") in fields
    assert ("event[all_day]", "0") in fields and ("event[all_day]", "1") not in fields
    assert [v for n, v in fields if n == "event[duration]"] == ["1800"]  # disabled select skipped
    checked = forms.set_field(fields, "event[all_day]", "1")
    assert [v for n, v in checked if n == "event[all_day]"] == ["1"]
    unchecked = forms.set_field(checked, "event[all_day]", None)
    assert [v for n, v in unchecked if n == "event[all_day]"] == []
    unchecked = forms.set_field(fields, "event[all_day]", None)
    assert [v for n, v in unchecked if n == "event[all_day]"] == ["0"]
    multi = forms.set_field(fields, "ids[]", ["1", "2"])
    assert [v for n, v in multi if n == "ids[]"] == ["", "1", "2"]
    assert forms.csrf_token(soup, form) == "meta-tok"


def test_match_choices():
    options = {"Initiative & Planning": "1", "Challenge & Skills": "2", "Collaborative Skills": "3"}
    assert forms.match_choices(["initiative", "Challenge & Skills"], options, "outcome") == ["1", "2"]
    with pytest.raises(ValueError, match="ambiguous"):
        forms.match_choices(["skills"], options, "outcome")


def test_to_html():
    assert to_html("a <b>\n\nnext") == "<p>a &lt;b&gt;</p><p>next</p>"
    assert to_html("<p>kept</p>") == "<p>kept</p>"
    linked = to_html("see https://example.com/a?b=1&c=2.")
    assert linked == (
        '<p>see <a href="https://example.com/a?b=1&amp;c=2" target="_blank" rel="noopener">'
        "https://example.com/a?b=1&amp;c=2</a>.</p>"
    )


def test_ids_must_be_numeric():
    from managebac_mcp.writes import _id

    assert _id(" 123 ", "x") == "123"
    for bad in ("../x", "1?a=b", "", "12a", "1/2"):
        with pytest.raises(ValueError, match="numeric"):
            _id(bad, "x")


@respx.mock
async def test_write_rejects_path_tricks_before_any_request():
    mock_login()
    async with Client(make_server()) as client:
        res = await client.call_tool("delete_cas_experience", {"experience_id": "1/../2"})
    assert res.is_error and "numeric" in text_of(res)


@respx.mock
async def test_failed_lookup_after_save_still_reports_success():
    from managebac_mcp.writes import Plan, Writer

    mock_login()
    respx.post(f"{BASE}/student/events").mock(
        return_value=httpx.Response(200, headers={"x-xhr-redirect": f"{BASE}/student/events/5"}, text="")
    )
    svc = ManageBac(ManageBacClient(Credentials(BASE, "a@b.c", "pw")))

    async def boom(_):
        raise RuntimeError("lookup failed")

    out = await Writer(svc).execute(Plan(action="x", details={}, path="/student/events", after=boom))
    assert out["done"] is True and "saved" in out["note"]


def test_local_file_limits(tmp_path):
    from managebac_mcp.writes import _local_file

    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG\r\n")
    doc = tmp_path / "notes.txt"
    doc.write_text("x")
    assert _local_file(str(img), image=True)[2] == "image/png"
    assert _local_file(str(doc))[0] == "notes.txt"
    with pytest.raises(ValueError, match="JPEG, PNG and GIF"):
        _local_file(str(doc), image=True)
    with pytest.raises(ValueError, match="not found"):
        _local_file(str(tmp_path / "missing.png"))


def test_interpret_responses():
    req = httpx.Request("POST", f"{BASE}/x")
    ok = forms.interpret(httpx.Response(200, headers={"x-xhr-redirect": f"{BASE}/student/events/5"}, request=req))
    assert ok.ok and ok.redirect_path == "/student/events/5"
    plain = forms.interpret(httpx.Response(302, headers={"location": f"{BASE}/student/ib/activity/cas"}, request=req))
    assert plain.ok
    bad = forms.interpret(
        httpx.Response(200, text='<div class="invalid-feedback">Name can\'t be blank</div>', request=req)
    )
    assert not bad.ok and bad.errors == ["Name can't be blank"]
    expired = forms.interpret(httpx.Response(302, headers={"location": f"{BASE}/login"}, request=req))
    assert not expired.ok


def test_confirmations_are_single_use_and_bound_to_args():
    c = Confirmations(ttl=60)
    key = Confirmations.key("tool", {"a": 1})
    code = c.issue(key)
    assert not c.consume(code, Confirmations.key("tool", {"a": 2}))  # consumed even on mismatch
    code = c.issue(key)
    assert c.consume(code, key)
    assert not c.consume(code, key)
    expired = Confirmations(ttl=-1)
    assert not expired.consume(expired.issue(key), key)


def make_server() -> MCPServer:
    server = MCPServer(name="test")
    svc = ManageBac(ManageBacClient(Credentials(BASE, "a@b.c", "pw")))

    async def run(op):
        try:
            return await op(svc)
        except (ManageBacError, ValueError) as exc:
            raise ToolError(str(exc)) from exc

    register_write_tools(server, run)
    return server


def mock_login():
    respx.get(f"{BASE}/login").mock(return_value=httpx.Response(200, text=LOGIN_PAGE))
    respx.post(f"{BASE}/sessions").mock(return_value=httpx.Response(302, headers={"Location": f"{BASE}/student/home"}))
    respx.get(f"{BASE}/student/home").mock(return_value=httpx.Response(200, text="<main>home</main>"))


def text_of(res) -> str:
    return "".join(getattr(c, "text", "") for c in res.content)


def data(res) -> dict:
    assert not res.is_error, text_of(res)
    return res.structured_content or json.loads(text_of(res))


@respx.mock
async def test_create_event_preview_then_confirm():
    mock_login()
    respx.get(f"{BASE}/student/events/new").mock(return_value=httpx.Response(200, text=EVENT_FORM))
    post = respx.post(f"{BASE}/student/events").mock(
        return_value=httpx.Response(200, headers={"x-xhr-redirect": f"{BASE}/student/events/777"}, text="")
    )
    args = {"name": "Revise", "date": "2026-12-03", "time": "10:30", "duration_minutes": 60, "notes": "ch. 4"}
    async with Client(make_server()) as client:
        preview = data(await client.call_tool("create_calendar_event", args))
        assert preview["status"] == "preview" and post.call_count == 0
        assert preview["details"]["time"] == "10:30"

        wrong = await client.call_tool("create_calendar_event", {**args, "name": "Other", "confirmation_code": "x"})
        assert wrong.is_error and post.call_count == 0

        done = await client.call_tool(
            "create_calendar_event", {**args, "confirmation_code": preview["confirmation_code"]}
        )
        assert data(done)["event_id"] == "777"
        assert post.call_count == 1

        again = await client.call_tool(
            "create_calendar_event", {**args, "confirmation_code": preview["confirmation_code"]}
        )
        assert again.is_error and post.call_count == 1

    sent = post.calls[0].request
    body = parse_qs(sent.content.decode())
    assert body["authenticity_token"] == ["meta-tok"]
    assert body["event[name]"] == ["Revise"]
    assert body["event[start_at]"] == ["December 3, 2026"]
    assert body["event[start_at(4i)]"] == ["10"] and body["event[start_at(5i)]"] == ["30"]
    assert body["event[duration]"] == ["3600"]
    assert body["event[notes]"] == ["<p>ch. 4</p>"]
    assert sent.headers["x-csrf-token"] == "meta-tok"


@respx.mock
async def test_invalid_duration_is_rejected_before_sending():
    mock_login()
    respx.get(f"{BASE}/student/events/new").mock(return_value=httpx.Response(200, text=EVENT_FORM))
    post = respx.post(f"{BASE}/student/events")
    async with Client(make_server()) as client:
        res = await client.call_tool(
            "create_calendar_event", {"name": "x", "date": "2026-12-03", "duration_minutes": 45}
        )
    assert res.is_error and "duration_minutes" in text_of(res)
    assert post.call_count == 0


@respx.mock
async def test_rejected_change_reports_errors():
    mock_login()
    respx.get(f"{BASE}/student/events/new").mock(return_value=httpx.Response(200, text=EVENT_FORM))
    respx.post(f"{BASE}/student/events").mock(
        return_value=httpx.Response(200, text='<span class="invalid-feedback">Date is invalid</span>')
    )
    args = {"name": "x", "date": "2026-12-03"}
    async with Client(make_server()) as client:
        preview = data(await client.call_tool("create_calendar_event", args))
        res = await client.call_tool(
            "create_calendar_event", {**args, "confirmation_code": preview["confirmation_code"]}
        )
    assert res.is_error and "Date is invalid" in text_of(res)


@respx.mock
async def test_delete_only_personal_events():
    mock_login()
    respx.get(f"{BASE}/student/events/9").mock(return_value=httpx.Response(200, text="<main>School event</main>"))
    async with Client(make_server()) as client:
        res = await client.call_tool("delete_calendar_event", {"event_id": "9"})
    assert res.is_error and "personal events" in text_of(res)


async def test_write_tools_are_opt_in():
    from managebac_mcp.server import mcp

    async with Client(mcp) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert "create_calendar_event" not in names and "delete_cas_experience" not in names


async def test_write_tool_annotations():
    async with Client(make_server()) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert len(tools) == 13
    for name, tool in tools.items():
        assert tool.annotations and tool.annotations.read_only_hint is False, name
        assert "confirmation_code" in tool.input_schema["properties"], name
    assert tools["delete_cas_experience"].annotations.destructive_hint
    assert not tools["create_calendar_event"].annotations.destructive_hint

import httpx
import pytest
import respx

from managebac_mcp.client import Credentials, ManageBacClient, normalize_base_url
from managebac_mcp.errors import AuthenticationError

BASE = "https://example.managebac.com"
LOGIN_PAGE = """<form action="/sessions" method="post">
<input name="authenticity_token" value="tok123"><input name="login"><input name="password" type="password">
</form>"""


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example", BASE),
        ("example.managebac.com", BASE),
        ("https://example.managebac.com/student/home", BASE),
        ("  example.managebac.cn/ ", "https://example.managebac.cn"),
    ],
)
def test_normalize_base_url(raw, expected):
    assert normalize_base_url(raw) == expected


@pytest.mark.parametrize("raw", ["", "invalid host!!", "https://"])
def test_normalize_base_url_rejects(raw):
    with pytest.raises(ValueError):
        normalize_base_url(raw)


@respx.mock
async def test_unreachable_school_is_upstream_error():
    from managebac_mcp.errors import UpstreamError

    respx.get(f"{BASE}/login").mock(side_effect=httpx.ConnectError("dns"))
    async with ManageBacClient(Credentials(BASE, "a@b.c", "pw")) as client:
        with pytest.raises(UpstreamError, match="Could not reach"):
            await client.login()


def test_credentials_repr_hides_password():
    assert "secret" not in repr(Credentials(BASE, "a@b.c", "secret"))


@respx.mock
async def test_login_success_and_reauth():
    respx.get(f"{BASE}/login").mock(return_value=httpx.Response(200, text=LOGIN_PAGE))
    login = respx.post(f"{BASE}/sessions").mock(
        return_value=httpx.Response(302, headers={"Location": f"{BASE}/student/home"})
    )
    respx.get(f"{BASE}/student/home").mock(return_value=httpx.Response(200, text="<main>home</main>"))
    pages = respx.get(f"{BASE}/student/classes/my").mock(
        side_effect=[
            httpx.Response(302, headers={"Location": f"{BASE}/login"}),
            httpx.Response(200, text="<main>classes</main>"),
        ]
    )
    async with ManageBacClient(Credentials(BASE, "a@b.c", "pw")) as client:
        html = await client.get_html("/student/classes/my")
    assert "classes" in html
    assert client.role == "student"
    assert login.call_count == 2  # initial login + transparent re-login after expiry
    assert pages.call_count == 2
    body = login.calls[0].request.content.decode()
    assert "authenticity_token=tok123" in body and "login=a%40b.c" in body


@respx.mock
async def test_login_rejected():
    from managebac_mcp.errors import CredentialsRejected

    respx.get(f"{BASE}/login").mock(return_value=httpx.Response(200, text=LOGIN_PAGE))
    respx.post(f"{BASE}/sessions").mock(return_value=httpx.Response(200, text=LOGIN_PAGE))
    async with ManageBacClient(Credentials(BASE, "a@b.c", "bad")) as client:
        with pytest.raises(CredentialsRejected):
            await client.login()


@respx.mock
async def test_expired_session_is_not_a_rejected_password():
    from managebac_mcp.errors import CredentialsRejected

    respx.get(f"{BASE}/login").mock(return_value=httpx.Response(200, text=LOGIN_PAGE))
    respx.post(f"{BASE}/sessions").mock(return_value=httpx.Response(302, headers={"Location": f"{BASE}/student/home"}))
    respx.get(f"{BASE}/student/home").mock(return_value=httpx.Response(200, text="<main>home</main>"))
    respx.post(f"{BASE}/student/events").mock(return_value=httpx.Response(302, headers={"Location": f"{BASE}/login"}))
    async with ManageBacClient(Credentials(BASE, "a@b.c", "pw")) as client:
        with pytest.raises(AuthenticationError) as info:
            await client.send_form("POST", "/student/events", [("a", "b")], token="t", referer="/student")
    assert not isinstance(info.value, CredentialsRejected)


@respx.mock
async def test_sso_only_school():
    respx.get(f"{BASE}/login").mock(return_value=httpx.Response(200, text="<a href='/auth/google'>Google</a>"))
    async with ManageBacClient(Credentials(BASE, "a@b.c", "pw")) as client:
        with pytest.raises(AuthenticationError, match="single sign-on"):
            await client.login()

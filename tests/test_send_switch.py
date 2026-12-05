import asyncio

from roundcube_mcp import server

SEND_TOOLS = {"send_email", "reply_email", "reply_all", "forward_email"}


def _names(allow_send):
    tools = asyncio.run(server.build_server(allow_send=allow_send).list_tools())
    return {tool.name for tool in tools}


def test_send_tools_are_hidden_by_default(monkeypatch):
    monkeypatch.delenv("MAIL_ALLOW_SEND", raising=False)
    names = {tool.name for tool in asyncio.run(server.build_server().list_tools())}
    assert not (names & SEND_TOOLS)
    assert "create_draft" in names


def test_send_tools_appear_only_when_enabled(monkeypatch):
    assert not (_names(False) & SEND_TOOLS)
    assert SEND_TOOLS <= _names(True)


def test_env_switch_turns_sending_on(monkeypatch):
    monkeypatch.setenv("MAIL_ALLOW_SEND", "true")
    names = {tool.name for tool in asyncio.run(server.build_server().list_tools())}
    assert SEND_TOOLS <= names

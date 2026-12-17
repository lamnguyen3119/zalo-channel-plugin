"""Offline smoke tests for the Zalo channel (no network, no token)."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import importlib.util  # noqa: E402
import types  # noqa: E402

# QwenPaw loads the entry point as a package module; mirror that so the
# relative import `from .zalo import ...` works in the test harness.
_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = types.ModuleType("zalo_plugin_pkg")
_pkg.__path__ = [_root]
sys.modules["zalo_plugin_pkg"] = _pkg


def _load(name, filename, is_pkg=False):
    spec = importlib.util.spec_from_file_location(
        f"zalo_plugin_pkg.{name}", filename,
        submodule_search_locations=[os.path.dirname(filename)] if is_pkg else None,
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"zalo_plugin_pkg.{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


_load("zalo", os.path.join(_root, "zalo", "__init__.py"), is_pkg=True)
_load("zalo_plugin", os.path.join(_root, "zalo_plugin.py"))
plugin = sys.modules["zalo_plugin_pkg.zalo_plugin"].plugin
from zalo_plugin_pkg.zalo import ZaloChannel, markdown_to_zalo_html  # noqa: E402
from zalo_plugin_pkg.zalo import BotCreatorClient, BotCreatorMessage, ZaloBotApiError  # noqa: E402
from qwenpaw.app.channels.base import BaseChannel  # noqa: E402
from qwenpaw.schemas import ImageContent, TextContent, FileContent, ContentType  # noqa: E402


def test_markdown():
    src = "# Báo cáo\n\n**Quan trọng**: *lưu ý* ~~cũ~~ và `code`. Xem [link](https://a.b/c).\n- mục 1\n- mục 2\n\n```python\nprint('<hi>')\n```"
    out = markdown_to_zalo_html(src)
    print("MD ->", out)
    assert out.startswith("<h1>Báo cáo</h1>"), out
    assert "<b>Quan trọng</b>" in out
    assert "<i>lưu ý</i>" in out
    assert "<s>cũ</s>" in out
    assert "link (https://a.b/c)" in out
    assert "• mục 1" in out
    assert "&lt;hi&gt;" in out and "<hi>" not in out
    plain = markdown_to_zalo_html("Chào Sếp, không có gì đặc biệt 100%.")
    assert plain == "Chào Sếp, không có gì đặc biệt 100%.", plain


def test_channel_parsing():
    ch = ZaloChannel(process=None, bot_token="x")
    ch._bot_name = "Linh Bot"
    ev = {
        "event_name": "message.text.received",
        "message": {
            "message_id": "m1",
            "text": "  @Linh Bot   tóm tắt giúp mình file này ",
            "from": {"id": "u1", "display_name": "An", "is_bot": False},
            "chat": {"id": "c1", "chat_type": "GROUP"},
        },
    }
    req = ch.build_agent_request_from_native(ev)
    assert req is not None and req.session_id == "zalo:group:c1", req.session_id
    assert req.channel_meta["chat_id"] == "c1" and req.channel_meta["bot_mentioned"]
    assert req.input[0].content[0].text.startswith("[An trong nhóm]: tóm tắt"), req.input[0].content[0].text

    ch.require_mention = True
    quiet = {**ev, "message": {**ev["message"], "text": "chào cả nhà"}}
    assert ch.build_agent_request_from_native(quiet) is None

    img = {"event_name": "message.image.received",
           "message": {"message_id": "m2", "photo_url": "https://x/y.png", "caption": "ảnh này là gì",
                       "from": {"id": "u2"}, "chat": {"id": "u2", "chat_type": "PRIVATE"}}}
    req2 = ch.build_agent_request_from_native(img)
    assert req2.session_id == "zalo:dm:u2"
    kinds = [p.type for p in req2.input[0].content]
    assert ContentType.TEXT in kinds and ContentType.IMAGE in kinds, kinds

    assert ch.build_agent_request_from_native({"event_name": "user.followed"}) is None


def test_outbound():
    ch = ZaloChannel(process=None, bot_token="x")
    items = ch._parse_outbound("<think>nội bộ, không gửi</think>\n\nĐây là **kết quả**\n![img](https://x/a.png)\n[IMAGE: /tmp/p.png]\n[STICKER: s-1]\nxem https://x/b.jpg nhé")
    kinds = [i.kind for i in items]
    print("outbound:", kinds, [(i.kind, i.media) for i in items if i.media])
    assert kinds == ["text", "photo", "photo", "sticker", "photo"], kinds
    assert "**kết quả**" in items[0].body and "nội bộ" not in items[0].body
    assert "[IMAGE" not in items[0].body and "a.png" not in items[0].body
    assert ch._parse_outbound("null") == []
    chunks = ch._split_text("dòng\n" * 1500)
    assert all(len(c) <= 2000 for c in chunks) and len(chunks) > 1


def test_client_forms():
    async def run():
        c = BotCreatorClient("123")
        assert c._base == "https://bot-api.zaloplatforms.com/bot123"
        f = await c._media_form("photo", "https://x/a.png", frozenset(), 10**9)
        assert f._is_multipart is False
        with open("/tmp/_zt.png", "wb") as fh:
            fh.write(b"\x89PNG" + b"0" * 100)
        f = await c._media_form("photo", "/tmp/_zt.png", frozenset({".png"}), 10**9)
        assert f._is_multipart is True
        try:
            await c._media_form("voice", "/tmp/_zt.png", frozenset({".aac"}), 10**9)
            raise AssertionError("should reject .png as voice")
        except ZaloBotApiError as e:
            assert e.code == -3
        try:
            await c._media_form("photo", "/tmp/_zt.png", frozenset({".png"}), 10)
            raise AssertionError("should reject oversize")
        except ZaloBotApiError as e:
            assert "too large" in str(e)
        os.remove("/tmp/_zt.png")
        m = BotCreatorMessage({"event_name": "message.text.received", "message": {"text": "hi", "from": {"id": "1"}, "chat": {"id": "1", "chat_type": "PRIVATE"}}})
        assert m.is_message_event and m.text == "hi" and m.chat_id == "1"
    asyncio.run(run())


def test_base_contract():
    assert issubclass(ZaloChannel, BaseChannel)
    for name in ("start", "stop", "send", "send_media", "send_content_parts", "build_agent_request_from_native",
                 "resolve_session_id", "get_to_handle_from_request", "health_check", "from_config"):
        assert callable(getattr(ZaloChannel, name)), name
    ch = ZaloChannel.from_config(process=None, config={"bot_token": "t", "mode": "polling", "webhook_url": "https://h/api/plugin/zalo/webhook"})
    assert ch.mode == "polling" and ch.webhook_url.endswith("/webhook") and ch.max_message_len == 2000
    r = ZaloChannel.get_webhook_router()
    paths = sorted({route.path for route in r.routes})
    assert paths == ["/webhook"], paths
    names = [f["name"] for f in sys.modules["zalo_plugin_pkg.zalo_plugin"].CONFIG_FIELDS]
    for key in ("bot_token", "mode", "secret_token", "webhook_url"):
        assert key in names, names


if __name__ == "__main__":
    for fn in (test_markdown, test_channel_parsing, test_outbound, test_client_forms, test_base_contract):
        fn()
        print("OK", fn.__name__)
    print("ALL PASS")

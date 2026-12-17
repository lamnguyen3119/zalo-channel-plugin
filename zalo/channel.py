"""Zalo channel for QwenPaw — native Zalo Bot API integration.

Receives events through a webhook (recommended in production) or
``getUpdates`` long polling (development), and replies with the full set of
Zalo Bot API message types: text (with Markdown/HTML formatting), photos
(URL or uploaded local files), stickers, voice messages and files.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from qwenpaw.app.channels.base import BaseChannel
from qwenpaw.app.channels.renderer import ChannelDisplayConfig
from qwenpaw.schemas import (
    AgentRequest,
    AudioContent,
    ContentType,
    FileContent,
    ImageContent,
    TextContent,
    VideoContent,
)

from .client import (
    MAX_TEXT_LEN,
    BotCreatorClient,
    BotCreatorMessage,
    ZaloBotApiError,
)

logger = logging.getLogger(__name__)

WEBHOOK_SECRET_HEADER = "X-Bot-Api-Secret-Token"


class RateLimiter:
    """Sliding-window limiter (per chat in groups, per user in DMs)."""

    def __init__(self, max_requests: int = 30, window_seconds: float = 60.0):
        self._max = max_requests
        self._window = window_seconds
        self._buckets: Dict[str, List[float]] = defaultdict(list)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._buckets[key]
        cutoff = now - self._window
        while bucket and bucket[0] < cutoff:
            bucket.pop(0)
        if len(bucket) >= self._max:
            return False
        bucket.append(now)
        return True

    def reset(self, key: str) -> None:
        self._buckets.pop(key, None)


@dataclass
class GroupState:
    chat_id: str
    last_message_at: float = 0.0
    message_count: int = 0
    speaker_ids: set = field(default_factory=set)


@dataclass
class _Outbound:
    kind: str  # text | photo | sticker | voice | file
    body: str = ""
    media: Any = None  # url, path or (bytes, filename)
    caption: str = ""


# ── Regex helpers ─────────────────────────────────────────────────────

_IMAGE_TOKEN_RE = re.compile(r"\[IMAGE\s*:\s*(\S+?)\s*\]", re.IGNORECASE)
_STICKER_TOKEN_RE = re.compile(r"\[STICKER\s*:\s*(\S+?)\s*\]", re.IGNORECASE)
_VOICE_TOKEN_RE = re.compile(r"\[VOICE\s*:\s*(\S+?)\s*\]", re.IGNORECASE)
_FILE_TOKEN_RE = re.compile(r"\[FILE\s*:\s*(\S+?)\s*\]", re.IGNORECASE)
_MARKDOWN_IMG_RE = re.compile(r"!\[[^\]]*\]\(\s*(https?://\S+?)\s*\)", re.IGNORECASE)
_URL_IMG_RE = re.compile(r"(https?://\S+?\.(?:png|jpg|jpeg|gif|webp|bmp)(?:\?[^\s)]*)?)", re.IGNORECASE)
_THINK_BLOCK_RE = re.compile(r"\s*<think(?:ing)?\b[^>]*>.*?</think(?:ing)?\s*>", re.DOTALL | re.IGNORECASE)
_LEADING_NULL_RE = re.compile(r"^\s*(null|none|undefined|nil|nan)\s*\n\n", re.IGNORECASE)
_THINKING_LABELS = frozenset({"thinking", "reasoning", "suy nghĩ", "đang suy nghĩ"})
_NULL_TOKENS = frozenset({"null", "none", "undefined", "nil", "nan", "n/a", "()"})


def _is_http_url(value: str) -> bool:
    return bool(value and re.match(r"^https?://", value, re.IGNORECASE))


# ── Markdown → Zalo markup ────────────────────────────────────────────
#
# sendMessage supports a limited HTML subset: <b>/<strong>, <i>/<em>, <u>,
# <s>/<del>/<strike>, <h1>..<h6>, <ul>/<ol>/<li>, <p>/<div> and inline
# style="...". Unknown tags are stripped but their text is kept, so we
# convert the Markdown the agent emits into that subset and send with
# parse_mode="html". Anything HTML cannot express (code fences) is left as
# plain text, which Zalo renders verbatim.

_MD_CODE_BLOCK = re.compile(r"```[a-zA-Z0-9_+-]*\n(.*?)```", re.DOTALL)
_MD_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
_MD_ITALIC_STAR = re.compile(r"(?<!\*)\*([^*\n]+?)\*(?!\*)")
_MD_ITALIC_UNDER = re.compile(r"(?<![\w_])_([^_\n]+?)_(?![\w_])")
_MD_STRIKE = re.compile(r"~~(.+?)~~")
_MD_CODE_SPAN = re.compile(r"`([^`\n]+)`")
_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$", re.MULTILINE)
_MD_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_MD_BULLET = re.compile(r"^(\s*)[-*+]\s+", re.MULTILINE)


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def markdown_to_zalo_html(text: str) -> str:
    """Convert common Markdown to Zalo's supported HTML subset.

    Zalo's ``parse_mode="markdown"`` chokes on mixed emphasis and nested
    constructs, so we normalize to HTML instead, which is deterministic.
    """
    if not text:
        return ""

    # 1. Pull out fenced/inline code so the markup pass leaves it alone.
    code_blocks: List[str] = []

    def _stash_code(match: "re.Match[str]") -> str:
        code_blocks.append(match.group(1))
        return f"\x00CB{len(code_blocks) - 1}\x00"

    text = _MD_CODE_BLOCK.sub(_stash_code, text)
    code_spans: List[str] = []

    def _stash_span(match: "re.Match[str]") -> str:
        code_spans.append(match.group(1))
        return f"\x00CS{len(code_spans) - 1}\x00"

    text = _MD_CODE_SPAN.sub(_stash_span, text)

    # 2. Escape everything that is left, then add our own tags.
    text = _escape_html(text)

    # 3. Headings (before bold so "#" is not part of the run).
    def _heading(match: "re.Match[str]") -> str:
        level = min(len(match.group(1)), 4)  # h5/h6 are plain bold in Zalo
        return f"<h{level}>{match.group(2)}</h{level}>"

    text = _MD_HEADING.sub(_heading, text)

    text = _MD_LINK.sub(lambda m: f'{m.group(1)} ({m.group(2)})', text)
    text = _MD_BOLD.sub(r"<b>\1</b>", text)
    text = _MD_STRIKE.sub(r"<s>\1</s>", text)
    text = _MD_ITALIC_UNDER.sub(r"<i>\1</i>", text)
    text = _MD_ITALIC_STAR.sub(r"<i>\1</i>", text)
    text = _MD_BULLET.sub(r"\1• ", text)

    # 4. Restore code, escaped, inside <p> so line breaks survive.
    for index, block in enumerate(code_blocks):
        text = text.replace(
            f"\x00CB{index}\x00",
            f"<p>{_escape_html(block.rstrip())}</p>",
        )
    for index, span in enumerate(code_spans):
        text = text.replace(f"\x00CS{index}\x00", _escape_html(span))
    return text.strip()


# ── Webhook router ────────────────────────────────────────────────────


def _create_webhook_router() -> APIRouter:
    router = APIRouter()

    def _channel() -> Optional["ZaloChannel"]:
        return ZaloChannel._active_channel

    @router.get("/webhook")
    async def verify_webhook(request: Request) -> JSONResponse:
        channel = _channel()
        if channel is None:
            return JSONResponse({"error": "channel not ready"}, status_code=503)
        return JSONResponse({"success": True})

    @router.post("/webhook")
    async def receive_webhook(request: Request) -> JSONResponse:
        channel = _channel()
        if channel is None:
            return JSONResponse({"success": False, "error": "channel not initialized"}, status_code=503)
        if channel.secret_token:
            provided = request.headers.get(WEBHOOK_SECRET_HEADER, "")
            if not hmac.compare_digest(provided, channel.secret_token):
                return JSONResponse({"success": False, "error": "invalid secret token"}, status_code=403)
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"success": False, "error": "invalid JSON"}, status_code=400)
        asyncio.create_task(channel.handle_native_payload(payload))
        return JSONResponse({"success": True})


    return router


# ── ZaloChannel ───────────────────────────────────────────────────────


class ZaloChannel(BaseChannel):
    channel = "zalo"
    _active_channel: Optional["ZaloChannel"] = None
    _webhook_router: Optional[APIRouter] = None

    def __init__(
        self,
        process=None,
        on_reply_sent=None,
        *,
        bot_token: str = "",
        secret_token: str = "",
        mode: str = "webhook",
        poll_interval: int = 30,
        max_retries: int = 3,
        max_message_len: int = MAX_TEXT_LEN,
        api_base_url: str = "",
        show_typing: bool = True,
        enable_markdown: bool = True,
        download_inbound_media: bool = False,
        dm_policy: str = "open",
        group_policy: str = "open",
        require_mention: bool = False,
        bot_prefix: str = "",
        webhook_url: str = "",
        display_config: Optional[ChannelDisplayConfig] = None,
        rate_limit_max: int = 30,
        rate_limit_window: float = 60.0,
        **kwargs,
    ):
        super().__init__(
            process=process,
            on_reply_sent=on_reply_sent,
            display_config=display_config,
            dm_policy=dm_policy,
            group_policy=group_policy,
            require_mention=require_mention,
        )
        self.bot_token = bot_token
        self.secret_token = secret_token
        self.mode = mode if mode in ("webhook", "polling") else "webhook"
        self.poll_interval = max(5, int(poll_interval))
        self.max_retries = max_retries
        self.max_message_len = max_message_len
        self.api_base_url = api_base_url
        self.show_typing = show_typing
        self.enable_markdown = enable_markdown
        self.download_inbound_media = download_inbound_media
        self.bot_prefix = bot_prefix
        self.webhook_url = webhook_url
        self._rate_limiter = RateLimiter(rate_limit_max, rate_limit_window)
        self._group_states: Dict[str, GroupState] = {}
        self._client: Optional[BotCreatorClient] = None
        self._poll_task: Optional[asyncio.Task] = None
        self._health_task: Optional[asyncio.Task] = None
        self._typing_tasks: Dict[str, asyncio.Task] = {}
        self._ingress_open = False

    # ---------------------------------------------------------- lifecycle

    @classmethod
    def get_webhook_router(cls) -> APIRouter:
        if cls._webhook_router is None:
            cls._webhook_router = _create_webhook_router()
        return cls._webhook_router

    @classmethod
    def from_config(
        cls,
        process,
        config,
        on_reply_sent=None,
        show_tool_details: bool = True,
        no_text_debounce: bool = True,
        **kwargs,
    ):
        if isinstance(config, dict):
            cfg = config
        else:
            cfg = {k: getattr(config, k, None) for k in dir(config) if not k.startswith("_")}

        def read(key: str, default: Any) -> Any:
            value = cfg.get(key, default)
            return default if value in (None, "") else value

        display_config = ChannelDisplayConfig.from_config(cfg, show_tool_details=show_tool_details)
        channel = cls(
            process=process,
            on_reply_sent=on_reply_sent,
            bot_token=str(cfg.get("bot_token", "") or ""),
            secret_token=str(cfg.get("secret_token", "") or ""),
            mode=str(read("mode", "webhook")),
            poll_interval=int(read("poll_interval", 30)),
            max_retries=int(read("max_retries", 3)),
            max_message_len=int(read("max_message_len", MAX_TEXT_LEN)),
            api_base_url=str(read("api_base_url", "")),
            show_typing=bool(read("show_typing", True)),
            enable_markdown=bool(read("enable_markdown", True)),
            download_inbound_media=bool(read("download_inbound_media", False)),
            dm_policy=str(read("dm_policy", "open")),
            group_policy=str(read("group_policy", "open")),
            require_mention=bool(cfg.get("require_mention", False)),
            bot_prefix=str(read("bot_prefix", "")),
            webhook_url=str(read("webhook_url", "")),
            display_config=display_config,
            rate_limit_max=int(read("rate_limit_max", 30)),
            rate_limit_window=float(read("rate_limit_window", 60.0)),
        )
        channel._no_text_debounce = no_text_debounce
        return channel

    async def start(self) -> None:
        if not self.bot_token:
            raise ValueError("ZaloChannel: bot_token is required")
        self._client = BotCreatorClient(
            bot_token=self.bot_token,
            api_base_url=self.api_base_url,
            max_retries=self.max_retries,
        )
        ZaloChannel._active_channel = self
        self._ingress_open = True

        me = await self._client.get_me()
        self._bot_name = str(me.get("account_name", "") or "")
        logger.info("Zalo: connected as %s (%s) — mode=%s", me.get("account_name", "?"), me.get("account_type", "?"), self.mode)

        if self.mode == "polling":
            # getUpdates and a registered webhook are mutually exclusive.
            await self._client.delete_webhook()
            self._poll_task = asyncio.create_task(self._poll_loop())
        elif self.webhook_url:
            result = await self._client.set_webhook(self.webhook_url, self.secret_token)
            logger.info("Zalo: setWebhook -> %s", {k: result.get(k) for k in ("url", "status", "verification")})
        self._health_task = asyncio.create_task(self._health_loop())
        logger.info("Zalo: channel started")

    async def stop(self) -> None:
        self._ingress_open = False
        for task in (self._poll_task, self._health_task, *self._typing_tasks.values()):
            if task and not task.done():
                task.cancel()
        self._poll_task = self._health_task = None
        self._typing_tasks.clear()
        if self._client:
            try:
                await self._client.close()
            except Exception:  # noqa: BLE001
                pass
            self._client = None
        if ZaloChannel._active_channel is self:
            ZaloChannel._active_channel = None

    async def refresh_webhook_or_token(self) -> None:
        """Re-create the API client after the token changed in settings."""
        if self._client is not None:
            old = self._client
            self._client = BotCreatorClient(
                bot_token=self.bot_token,
                api_base_url=self.api_base_url,
                max_retries=self.max_retries,
            )
            try:
                await old.close()
            except Exception:  # noqa: BLE001
                pass

    async def health_check(self) -> Dict[str, Any]:
        if not self._client:
            return {"channel": self.channel, "status": "not_started", "detail": "API client not initialised"}
        ping = await self._client.ping()
        if not ping.get("ok"):
            return {"channel": self.channel, "status": "unhealthy", "detail": str(ping.get("error", "ping failed"))}
        detail = f"mode={self.mode}"
        if self.mode == "webhook":
            info = await self._client.webhook_status()
            detail += f" webhook={info.get('url') or 'not registered'}"
        return {"channel": self.channel, "status": "healthy", "detail": detail}

    # ------------------------------------------------------------- loops

    async def _poll_loop(self) -> None:
        failures = 0
        while True:
            try:
                event = await self._client.get_updates(timeout=self.poll_interval)
                if event is not None:
                    failures = 0
                    asyncio.create_task(self.handle_native_payload(event))
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001
                failures += 1
                logger.warning("Zalo polling failed (%d/%d)", failures, self.max_retries)
                if failures >= max(1, self.max_retries):
                    logger.error("Zalo polling: giving up after %d consecutive failures", failures)
                    break
                await asyncio.sleep(min(2 ** failures, 30))
            else:
                await asyncio.sleep(0.1)

    async def _health_loop(self) -> None:
        while True:
            await asyncio.sleep(300)
            try:
                if self._client is None:
                    break
                ping = await self._client.ping()
                if not ping.get("ok"):
                    logger.warning("Zalo health check failed: %s", ping.get("error"))
            except asyncio.CancelledError:
                break
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------ inbound

    async def handle_native_payload(self, payload: dict) -> None:
        """Normalize a webhook/polling event and hand it to the agent."""
        try:
            request = self.build_agent_request_from_native(payload)
        except Exception:  # noqa: BLE001
            logger.exception("Zalo: failed to parse event")
            return
        if request is None:
            return
        meta = getattr(request, "channel_meta", None) or {}
        chat_id = str(meta.get("chat_id", "") or "")
        if chat_id and self.show_typing:
            self._start_typing(chat_id)
        try:
            await self._consume_one_request(request)
        finally:
            self._stop_typing(chat_id)

    def build_agent_request_from_native(self, native_payload: Any) -> Optional[AgentRequest]:
        msg = BotCreatorMessage(native_payload if isinstance(native_payload, dict) else {})
        if not msg.is_message_event:
            return None
        if msg.is_bot:
            return None

        is_group = msg.is_group
        if is_group:
            self._track_group_activity(msg)
        sender_name = msg.sender_name or f"user_{msg.sender_id[:6]}"
        rate_key = msg.chat_id if is_group else msg.sender_id
        if not self._rate_limiter.allow(rate_key):
            logger.info("Zalo: rate limit hit for %s", rate_key)
            return None

        text = msg.text or msg.caption or ""
        bot_mentioned = self._is_bot_mentioned(text)
        if is_group:
            text = self._strip_mentions(text)
            if self.require_mention and not bot_mentioned and not self._has_bot_command(text):
                return None

        content_parts = self._message_to_content_parts(msg, text_override=text if is_group else None)
        if not content_parts:
            return None
        if is_group and text:
            prefix = f"[{sender_name} trong nhóm]: "
            for part in content_parts:
                if getattr(part, "text", None):
                    part.text = prefix + part.text
                    break

        session_id = self.resolve_session_id(msg.sender_id, {"chat_type": msg.chat_type, "chat_id": msg.chat_id})
        request = self.build_agent_request_from_user_content(
            channel_id=self.channel,
            sender_id=msg.sender_id,
            session_id=session_id,
            content_parts=content_parts,
        )
        request.channel_meta = {
            "chat_id": msg.chat_id,
            "chat_type": msg.chat_type,
            "sender_name": sender_name,
            "is_group": is_group,
            "bot_mentioned": bot_mentioned,
            "message_id": msg.message_id,
        }
        return request

    def _message_to_content_parts(self, msg: BotCreatorMessage, text_override: Optional[str] = None) -> List[Any]:
        parts: List[Any] = []
        text = (msg.text or msg.caption or "").strip() if text_override is None else text_override.strip()
        if text:
            parts.append(TextContent(type=ContentType.TEXT, text=text))
        if msg.event_name == "message.link.received" and msg.link_url:
            link = msg.link_url
            if msg.title:
                link = f"{msg.title}: {link}"
            if msg.description:
                link += f"\n{msg.description}"
            parts.append(TextContent(type=ContentType.TEXT, text=link))
            if msg.thumbnail_url:
                parts.append(ImageContent(type=ContentType.IMAGE, image_url=msg.thumbnail_url, detail="auto"))
        if msg.photo_url:
            parts.append(ImageContent(type=ContentType.IMAGE, image_url=msg.photo_url, detail="auto"))
        if msg.sticker_url:
            parts.append(ImageContent(type=ContentType.IMAGE, image_url=msg.sticker_url, detail="auto"))
        elif msg.sticker_id:
            parts.append(TextContent(type=ContentType.TEXT, text=f"[Sticker: {msg.sticker_id}]"))
        if msg.voice_url:
            parts.append(TextContent(type=ContentType.TEXT, text=f"[Voice: {msg.voice_url}]"))
        if msg.file_url:
            parts.append(
                FileContent(
                    type=ContentType.FILE,
                    file_url=msg.file_url,
                    filename=msg.file_name or "file",
                )
            )
        if msg.event_name == "message.unsupported.received":
            parts.append(TextContent(type=ContentType.TEXT, text="[Unsupported message]"))
        return parts

    # ----------------------------------------------------------- typing

    def _start_typing(self, chat_id: str) -> None:
        if not chat_id or not self._client:
            return

        async def _loop() -> None:
            while True:
                try:
                    await self._client.send_action(chat_id, "typing")
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(4)

        if chat_id not in self._typing_tasks:
            self._typing_tasks[chat_id] = asyncio.create_task(_loop())

    def _stop_typing(self, chat_id: str) -> None:
        task = self._typing_tasks.pop(chat_id, None)
        if task and not task.done():
            task.cancel()

    # ------------------------------------------------------------ groups

    def _track_group_activity(self, msg: BotCreatorMessage) -> None:
        state = self._group_states.setdefault(msg.chat_id, GroupState(chat_id=msg.chat_id))
        state.last_message_at = time.monotonic()
        state.message_count += 1
        state.speaker_ids.add(msg.sender_id)

    def get_group_summary(self, chat_id: str) -> Optional[Dict[str, Any]]:
        state = self._group_states.get(chat_id)
        if not state:
            return None
        return {
            "chat_id": chat_id,
            "last_message_at": state.last_message_at,
            "message_count": state.message_count,
            "unique_speakers": len(state.speaker_ids),
        }

    def _is_bot_mentioned(self, text: str) -> bool:
        if not text:
            return False
        name = getattr(self, "_bot_name", "") or ""
        if name and name in text:
            return True
        return bool(re.search(r"@\w+", text))

    @staticmethod
    def _has_bot_command(text: str) -> bool:
        return bool(re.match(r"^\s*/\w+", text or ""))

    @staticmethod
    def _strip_mentions(text: str) -> str:
        # Group mentions arrive as "@Bot Name" at the start of the text.
        return re.sub(r"^\s*@[\w.\-]+(?:\s+[\w.\-]+)?\s*", "", text or "", count=1).strip()

    # ------------------------------------------------------------ send

    def get_to_handle_from_request(self, request: Any) -> str:
        meta = getattr(request, "channel_meta", None) or {}
        return str(meta.get("chat_id", "") or getattr(request, "user_id", "") or "")

    async def send_content_parts(
        self,
        to_handle: str,
        parts: List[Any],
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Text goes through :meth:`send` (which converts Markdown and media
        tokens); native media parts are sent as real Zalo media instead of
        the ``[Image: url]`` text fallback the base class uses."""
        text_parts: List[str] = []
        for part in parts:
            kind = getattr(part, "type", None)
            if kind == ContentType.TEXT and getattr(part, "text", None):
                text_parts.append(part.text or "")
            elif kind == ContentType.REFUSAL and getattr(part, "refusal", None):
                text_parts.append(part.refusal or "")
        body = "\n".join(text_parts).strip()
        if body:
            await self.send(to_handle, body, meta)
            self._mark_hook_delivery(None, meta, True)
        for part in parts:
            if getattr(part, "type", None) in (
                ContentType.IMAGE,
                ContentType.VIDEO,
                ContentType.AUDIO,
                ContentType.FILE,
            ):
                await self.send_media(to_handle, part, meta)
                self._mark_hook_delivery(None, meta, True)

    async def send(self, to_handle: str, text: str, meta: Optional[Dict[str, Any]] = None) -> None:
        """Send text; Markdown image syntax and media tokens become real media."""
        if not self._client:
            raise RuntimeError("Zalo channel is not started")
        chat_id = self._resolve_chat_id(to_handle, meta)
        outbound = self._parse_outbound(text or "")
        for item in outbound:
            await self._send_one(chat_id, item)

    async def send_media(self, to_handle: str, part: Any, meta: Optional[Dict[str, Any]] = None) -> None:
        """Send one native content part (image/video/audio/file) as real media."""
        if not self._client:
            raise RuntimeError("Zalo channel is not started")
        chat_id = self._resolve_chat_id(to_handle, meta)
        kind = getattr(part, "type", None)
        try:
            if kind == ContentType.IMAGE:
                source = getattr(part, "image_url", None) or getattr(part, "data", None)
                if source:
                    await self._client.send_photo(chat_id, source)
            elif kind == ContentType.AUDIO and getattr(part, "data", None):
                await self._client.send_voice(chat_id, part.data)
            elif kind == ContentType.FILE and getattr(part, "file_url", None):
                await self._client.send_file(chat_id, part.file_url, file_name=getattr(part, "filename", "") or "")
            elif kind == ContentType.VIDEO and getattr(part, "video_url", None):
                # Zalo has no dedicated video endpoint; sendFile accepts .mp4/.mov.
                await self._client.send_file(chat_id, part.video_url)
            else:
                logger.debug("Zalo: unsupported media part %s", kind)
        except ZaloBotApiError as exc:
            logger.error("Zalo: send_media failed (%s): %s", kind, exc)
            raise

    def _resolve_chat_id(self, to_handle: str, meta: Optional[Dict[str, Any]]) -> str:
        meta = meta or {}
        return str(meta.get("chat_id") or to_handle or "")

    def _parse_outbound(self, text: str) -> List[_Outbound]:
        text = self._strip_thinking(text)
        text = self._strip_null_tokens(text)
        if not text:
            return []
        outbound: List[_Outbound] = []
        remaining = text

        # Markdown/URL images become photo messages (not text with a raw URL).
        for match in _MARKDOWN_IMG_RE.finditer(remaining):
            outbound.append(_Outbound("photo", media=match.group(1)))
        remaining = _MARKDOWN_IMG_RE.sub("", remaining)

        for regex, kind in (
            (_IMAGE_TOKEN_RE, "photo"),
            (_STICKER_TOKEN_RE, "sticker"),
            (_VOICE_TOKEN_RE, "voice"),
            (_FILE_TOKEN_RE, "file"),
        ):
            for match in regex.finditer(remaining):
                outbound.append(_Outbound(kind, media=match.group(1)))
            remaining = regex.sub("", remaining)

        for match in _URL_IMG_RE.finditer(remaining):
            outbound.append(_Outbound("photo", media=match.group(1)))
        remaining = _URL_IMG_RE.sub("", remaining)

        remaining = re.sub(r"[ \t]+", " ", remaining)
        remaining = re.sub(r"\n{3,}", "\n\n", remaining).strip()
        if remaining:
            # Media first would reorder the reply; keep text first, then media.
            text_items = [
                _Outbound("text", body=chunk)
                for chunk in self._split_text(remaining)
            ]
            outbound = text_items + outbound
        return outbound

    async def _send_one(self, chat_id: str, item: _Outbound) -> None:
        prefix = f"{self.bot_prefix} " if self.bot_prefix else ""
        try:
            if item.kind == "text":
                body = prefix + item.body
                if self.enable_markdown:
                    html = markdown_to_zalo_html(body)
                    await self._client.send_text(chat_id, html, parse_mode="html")
                else:
                    await self._client.send_text(chat_id, body)
            elif item.kind == "photo":
                await self._client.send_photo(chat_id, item.media)
            elif item.kind == "sticker":
                await self._client.send_sticker(chat_id, item.media)
            elif item.kind == "voice":
                await self._client.send_voice(chat_id, item.media)
            elif item.kind == "file":
                await self._client.send_file(chat_id, item.media)
        except ZaloBotApiError as exc:
            logger.error("Zalo: send %s failed: %s", item.kind, exc)
            if item.kind == "text":
                # Retry as plain text in case the markup was the problem.
                try:
                    await self._client.send_text(chat_id, item.body)
                except ZaloBotApiError:
                    pass
            elif item.kind == "photo" and isinstance(item.media, str) and item.media.startswith("/"):
                await self._client.send_text(chat_id, f"📎 {item.media}")

    @staticmethod
    def _strip_thinking(text: str) -> str:
        if not text:
            return text
        text = _THINK_BLOCK_RE.sub("\n", text)
        kept = [
            line
            for line in text.splitlines()
            if line.strip().split(":")[0].strip().lower() not in _THINKING_LABELS
        ]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()

    @staticmethod
    def _strip_null_tokens(text: str) -> str:
        if not text:
            return text
        kept = [line for line in text.splitlines() if line.strip().lower() not in _NULL_TOKENS]
        return _LEADING_NULL_RE.sub("", "\n".join(kept)).strip()

    def _split_text(self, text: str) -> List[str]:
        max_len = self.max_message_len or MAX_TEXT_LEN
        if len(text) <= max_len:
            return [text]
        chunks: List[str] = []
        rest = text
        while len(rest) > max_len:
            cut = rest[:max_len].rfind("\n")
            if cut <= 0:
                cut = rest[:max_len].rfind(" ")
            if cut <= 0:
                cut = max_len
            chunks.append(rest[:cut].rstrip())
            rest = rest[cut:].lstrip()
        if rest:
            chunks.append(rest)
        return chunks

    # ---------------------------------------------------------- sessions

    def resolve_session_id(self, sender_id: str, channel_meta: Optional[Dict[str, Any]] = None) -> str:
        meta = channel_meta or {}
        if str(meta.get("chat_type", "")).upper() == "GROUP":
            return f"{self.channel}:group:{meta.get('chat_id', sender_id)}"
        return f"{self.channel}:dm:{sender_id}"

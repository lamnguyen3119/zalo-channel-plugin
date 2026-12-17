"""Zalo Channel — Polling + Webhook Bot Channel for QwenPaw v2."""

from __future__ import annotations

import asyncio, hashlib, hmac, json, logging, os, re, time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from qwenpaw.app.channels.base import BaseChannel
from qwenpaw.app.channels.renderer import ChannelDisplayConfig
from qwenpaw.schemas import AgentRequest, ContentType, FileContent, ImageContent, TextContent

from .client import BotCreatorApiError, BotCreatorClient, BotCreatorMessage

logger = logging.getLogger(__name__)

# ── Rate Limiter ──────────────────────────────────────────────────────

class RateLimiter:
    def __init__(self, max_requests=30, window_seconds=60.0):
        self._max = max_requests; self._window = window_seconds
        self._buckets: Dict[str, List[float]] = defaultdict(list)
    def allow(self, key: str) -> bool:
        now = time.monotonic(); bucket = self._buckets[key]
        cutoff = now - self._window
        while bucket and bucket[0] < cutoff: bucket.pop(0)
        if len(bucket) >= self._max: return False
        bucket.append(now); return True
    def reset(self, key: str) -> None: self._buckets.pop(key, None)

# ── Group State ───────────────────────────────────────────────────────

@dataclass
class GroupState:
    chat_id: str; last_message_at: float = 0.0
    message_count: int = 0; speaker_ids: set = field(default_factory=set)

# ── Magic-token regex ─────────────────────────────────────────────────

_IMAGE_TOKEN_RE = re.compile(r"\[IMAGE\s*:\s*(\S+?)\s*\]", re.IGNORECASE)
_STICKER_TOKEN_RE = re.compile(r"\[STICKER\s*:\s*(\S+?)\s*\]", re.IGNORECASE)
_VOICE_TOKEN_RE = re.compile(r"\[VOICE\s*:\s*(\S+?)\s*\]", re.IGNORECASE)
_FILE_TOKEN_RE = re.compile(r"\[FILE\s*:\s*(/\S+?)\s*\]", re.IGNORECASE)
_MARKDOWN_IMG_RE = re.compile(r"!\[[^\]]*\]\(\s*(https?://\S+?)\s*\)", re.IGNORECASE)
_URL_RE = re.compile(r"(https?://\S+?\.(?:png|jpg|jpeg|gif|webp|bmp)(?:\?[^\s)]*)?)", re.IGNORECASE)
_THINK_BLOCK_RE = re.compile(r"\s*<think(?:ing)?\b[^>]*>.*?</think(?:ing)?\s*>", re.DOTALL | re.IGNORECASE)
_LEADING_NULL_RE = re.compile(r"^\s*(null|none|undefined|nil|nan)\s*\n\n", re.IGNORECASE)
_NULL_TOKENS = frozenset({"null", "none", "undefined", "nil", "nan", "n/a", "()"})
_THINKING_LABELS = frozenset({"thinking", "reasoning", "suy nghĩ", "đang suy nghĩ"})

@dataclass
class OutboundAction:
    kind: str; payload: str; position: int = 0

# ── Webhook Router ────────────────────────────────────────────────────

def _compute_webhook_signature(secret: str, payload: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()

def _create_webhook_router() -> APIRouter:
    router = APIRouter()

    @router.get("/webhook")
    async def verify_webhook(request: Request) -> JSONResponse:
        from .channel import ZaloChannel
        channel = ZaloChannel._active_channel
        if channel is None:
            ZaloChannel._try_auto_recover()
            channel = ZaloChannel._active_channel
        if channel is None:
            return JSONResponse({"error": "channel not ready"}, status_code=503)
        return JSONResponse({"success": True})

    @router.post("/webhook")
    async def receive_webhook(request: Request) -> JSONResponse:
        from .channel import ZaloChannel
        channel = ZaloChannel._active_channel
        if channel is None:
            ZaloChannel._try_auto_recover()
            channel = ZaloChannel._active_channel
        if channel is None:
            return JSONResponse({"success": False, "error": "channel not initialized"}, status_code=503)
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"success": False, "error": "invalid JSON"}, status_code=400)
        if channel.secret_token:
            signature = request.headers.get("X-Zalo-Signature", "")
            expected = _compute_webhook_signature(channel.secret_token, json.dumps(payload, sort_keys=True, separators=(",", ":")))
            if signature and expected and signature != expected:
                return JSONResponse({"success": False, "error": "invalid signature"}, status_code=403)
        asyncio.create_task(channel._handle_event(payload))
        return JSONResponse({"success": True, "received": 1})

    return router

# ── ZaloChannel ───────────────────────────────────────────────────────

class ZaloChannel(BaseChannel):
    channel: str = "zalo"
    _active_channel: Optional["ZaloChannel"] = None
    _webhook_router: Optional[APIRouter] = None

    def __init__(self, process=None, on_reply_sent=None, *,
                 bot_token="", secret_token="", mode="webhook",
                 poll_interval=30, max_retries=3, max_message_len=2000,
                 api_base_url="", show_typing=True, require_mention=False,
                 dm_policy="open", group_policy="open", bot_prefix="",
                 display_config=None,
                 auto_reconnect=True, health_check_interval=300,
                 group_monitor_mode="loud", rate_limit_max=30, rate_limit_window=60.0,
                 **kwargs):
        super().__init__(process=process, on_reply_sent=on_reply_sent,
                         require_mention=require_mention, dm_policy=dm_policy,
                         group_policy=group_policy, display_config=display_config)
        self.bot_token = bot_token; self.secret_token = secret_token
        self.mode = mode; self.poll_interval = poll_interval
        self.max_retries = max_retries; self.max_message_len = max_message_len
        self.api_base_url = api_base_url; self.show_typing = show_typing
        self.bot_prefix = bot_prefix
        self.auto_reconnect = auto_reconnect; self.health_check_interval = health_check_interval
        self.group_monitor_mode = group_monitor_mode
        self._rate_limiter = RateLimiter(max_requests=rate_limit_max, window_seconds=rate_limit_window)
        self._group_states: Dict[str, GroupState] = {}
        self._reconnect_task: Optional[asyncio.Task] = None
        self._health_task: Optional[asyncio.Task] = None
        self._last_health_ok = True
        self._client: Optional[BotCreatorClient] = None
        self._poll_task: Optional[asyncio.Task] = None
        self._sender_to_chat: Dict[str, str] = {}
        self._last_event_id = 0

    @classmethod
    def get_webhook_router(cls) -> APIRouter:
        if cls._webhook_router is None:
            cls._webhook_router = _create_webhook_router()
        return cls._webhook_router

    @classmethod
    def _try_auto_recover(cls) -> None:
        try:
            from .zalo_plugin import plugin
            if hasattr(plugin, '_channel') and plugin._channel is not None:
                cls._active_channel = plugin._channel
                logger.info("Zalo: auto-recovered active_channel")
        except Exception as e:
            logger.debug("Zalo auto-recover: %s", e)

    @classmethod
    def from_config(cls, process, config, on_reply_sent=None, show_tool_details=True, no_text_debounce=True):
        if isinstance(config, dict): cfg = config
        else: cfg = {k: getattr(config, k, None) for k in dir(config) if not k.startswith("_")}
        display_config = ChannelDisplayConfig.from_config(cfg, show_tool_details=show_tool_details)
        return cls(
            process=process, on_reply_sent=on_reply_sent,
            bot_token=cfg.get("bot_token", ""), secret_token=cfg.get("secret_token", ""),
            mode=cfg.get("mode", "webhook"), poll_interval=int(cfg.get("poll_interval", 30)),
            max_retries=int(cfg.get("max_retries", 3)), max_message_len=int(cfg.get("max_message_len", 2000)),
            api_base_url=cfg.get("api_base_url", ""), show_typing=cfg.get("show_typing", True),
            require_mention=cfg.get("require_mention", False), dm_policy=cfg.get("dm_policy", "open"),
            group_policy=cfg.get("group_policy", "open"), bot_prefix=cfg.get("bot_prefix", ""),
            display_config=display_config,
            auto_reconnect=bool(cfg.get("auto_reconnect", True)),
            health_check_interval=int(cfg.get("health_check_interval", 300)),
            group_monitor_mode=cfg.get("group_monitor_mode", "loud"),
            rate_limit_max=int(cfg.get("rate_limit_max", 30)),
            rate_limit_window=float(cfg.get("rate_limit_window", 60.0)))

    async def start(self):
        if not self.bot_token: raise ValueError("ZaloChannel: bot_token required")
        self._client = BotCreatorClient(bot_token=self.bot_token, api_base_url=self.api_base_url, max_retries=self.max_retries)
        ZaloChannel._active_channel = self
        logger.info("ZaloChannel: started in %s mode", self.mode)
        # Verify token — but don't crash if it fails temporarily
        try:
            me = await self._client.get_me()
            logger.info("ZaloChannel: bot verified: %s", me.get("bot_name", "unknown"))
        except Exception as e:
            err_lower = str(e).lower()
            if any(k in err_lower for k in ["access token", "token", "unauthorized"]):
                logger.error("ZaloChannel: token invalid — %s (will retry in health loop)", e)
                # Don't raise — let health loop handle recovery
            elif any(k in err_lower for k in ["connect", "timeout", "dns", "name or service"]):
                logger.warning("ZaloChannel: network issue during start: %s (will retry)", e)
            else:
                logger.warning("ZaloChannel: health warning during start: %s", e)
        # Start background loops regardless of verification result
        if self.mode == "polling":
            self._poll_task = asyncio.create_task(self._poll_loop())
        if self.auto_reconnect:
            self._reconnect_task = asyncio.create_task(self._reconnect_loop())
        self._health_task = asyncio.create_task(self._health_loop())
        logger.info("ZaloChannel: background loops started (health=%ds, reconnect=%s)",
                    self.health_check_interval, self.auto_reconnect)

    async def stop(self):
        for t in [self._reconnect_task, self._health_task, self._poll_task]:
            if t: t.cancel()
        self._reconnect_task = self._health_task = self._poll_task = None
        if self._client:
            try: await self._client.close()
            except Exception: pass
        # Only clear _active_channel if THIS instance owns it
        if ZaloChannel._active_channel is self:
            ZaloChannel._active_channel = None

    async def health_check(self):
        if not self._client: return {"status": "not_started"}
        try:
            ping = await self._client.ping()
            return {"status": "healthy" if ping["ok"] else "degraded", "mode": self.mode, "ping": ping}
        except Exception as e:
            return {"status": "unhealthy", "mode": self.mode, "error": str(e)}

    async def _reconnect_loop(self):
        await asyncio.sleep(60)
        while True:
            try:
                if not self._client: break
                status = await self._client.webhook_status()
                if not status.get("ok"):
                    logger.warning("Zalo reconnect: failed: %s", status.get("error"))
                else:
                    pending = status.get("pending_update_count", 0)
                    if pending > 100:
                        logger.warning("Zalo reconnect: %d pending updates", pending)
            except asyncio.CancelledError: break
            except Exception: pass
            await asyncio.sleep(self.health_check_interval)

    async def _health_loop(self):
        await asyncio.sleep(120)
        while True:
            try:
                if not self._client: break
                ping = await self._client.ping()
                was_ok = self._last_health_ok; self._last_health_ok = ping["ok"]
                if not ping["ok"] and was_ok: logger.error("Zalo health: LOST")
                elif ping["ok"] and not was_ok: logger.info("Zalo health: RESTORED")
            except asyncio.CancelledError: break
            except Exception: self._last_health_ok = False
            await asyncio.sleep(self.health_check_interval)

    async def _poll_loop(self):
        failures = 0
        while True:
            try:
                events = await self._fetch_events()
                if events: failures = 0
                for e in events: asyncio.create_task(self._handle_event(e))
            except asyncio.CancelledError: break
            except Exception:
                failures += 1
                if failures >= self.max_retries:
                    logger.error("Zalo poll: too many failures"); break
            await asyncio.sleep(self.poll_interval)

    async def _fetch_events(self):
        if not self._client: return []
        try:
            events = await self._client.get_message(offset=self._last_event_id)
            if events: self._last_event_id = max(e.get("message_id", 0) for e in events)
            return events
        except BotCreatorApiError as e:
            logger.warning("Zalo fetch error: %s", e); return []

    async def _handle_event(self, event):
        msg = BotCreatorMessage(event)
        if not msg.is_message_event:
            if msg.event_name == "follow": await self._on_user_follow(msg)
            return
        is_group = msg.chat_type.upper() in ("GROUP", "SUPERGROUP", "CHANNEL")
        sender_name = msg.sender_name or f"user_{msg.sender_id[:6]}"

        # Rate limiting
        rate_key = msg.chat_id if is_group else msg.sender_id
        if not self._rate_limiter.allow(rate_key): return

        # Group tracking
        if is_group: self._track_group_activity(msg)

        # Group mention enforcement
        if is_group and self.group_monitor_mode == "mention_only":
            if not self._is_bot_mentioned_by_text(msg.text or ""): return

        # Silent mode logging
        if is_group and self.group_monitor_mode == "silent":
            logger.info("Zalo group [%s] %s: %s", msg.chat_id, sender_name, (msg.text or "")[:200])

        text = msg.text or ""
        if is_group and text: text = self._strip_mentions(text)

        session_id = self.resolve_session_id(msg.sender_id, {"chat_type": msg.chat_type, "chat_id": msg.chat_id})
        content_parts = self._zalo_to_content_parts(msg)

        if is_group and content_parts and text:
            group_prefix = f"[{sender_name} trong nhóm {msg.chat_id}]: "
            for part in content_parts:
                if hasattr(part, "text") and part.text:
                    part.text = group_prefix + part.text; break

        if not content_parts: return

        request = self.build_agent_request_from_user_content(
            channel_id="zalo", sender_id=msg.sender_id, session_id=session_id,
            content_parts=content_parts,
            channel_meta={"chat_id": msg.chat_id, "chat_type": msg.chat_type,
                          "sender_name": sender_name, "message_id": getattr(msg, "message_id", ""),
                          "is_group": is_group})
        self._sender_to_chat[msg.sender_id] = msg.chat_id
        await self._consume_one_request(request)

    def _track_group_activity(self, msg):
        chat_id = msg.chat_id
        if chat_id not in self._group_states:
            self._group_states[chat_id] = GroupState(chat_id=chat_id)
        state = self._group_states[chat_id]
        state.last_message_at = time.monotonic(); state.message_count += 1
        state.speaker_ids.add(msg.sender_id)

    def get_group_summary(self, chat_id):
        state = self._group_states.get(chat_id)
        if not state: return None
        return {"chat_id": chat_id, "last_message_at": state.last_message_at,
                "message_count": state.message_count, "unique_speakers": len(state.speaker_ids)}

    def reset_group_stats(self, chat_id): self._group_states.pop(chat_id, None)

    def _is_bot_mentioned_by_text(self, text):
        return bool(re.search(r'@\w*[Bb]ot\w*', text)) if text else False

    def _strip_mentions(self, text):
        return re.sub(r"^@[\w.]+\s*", "", text).lstrip()

    def _zalo_to_content_parts(self, msg):
        parts = []
        if msg.text: parts.append(TextContent(type=ContentType.TEXT, text=msg.text))
        if hasattr(msg, "photo") and msg.photo:
            parts.append(ImageContent(type=ContentType.IMAGE, image_url=msg.photo, detail="auto"))
            if msg.caption: parts.append(TextContent(type=ContentType.TEXT, text=msg.caption))
        if hasattr(msg, "voice_url") and msg.voice_url:
            parts.append(TextContent(type=ContentType.TEXT, text=f"[Voice: {msg.voice_url}]"))
        sticker = getattr(msg, "sticker", None)
        if sticker:
            url = sticker.get("url") if isinstance(sticker, dict) else getattr(msg, "sticker_url", "")
            if url: parts.append(ImageContent(type=ContentType.IMAGE, image_url=url, detail="auto"))
        for att in getattr(msg, "attachments", []) or []:
            if att.get("type") == "image":
                url = (att.get("payload", {}) or {}).get("url", "")
                if url: parts.append(ImageContent(type=ContentType.IMAGE, image_url=url, detail="auto"))
            elif att.get("type") == "file":
                p = att.get("payload", {}) or {}
                parts.append(FileContent(type=ContentType.FILE, file_url=p.get("url", ""),
                                         file_name=p.get("name", "file"),
                                         file_size=int(p.get("size", 0)) if p.get("size") else 0))
        return parts

    def get_to_handle_from_request(self, request):
        meta = getattr(request, "channel_meta", None) or {}
        return str(meta.get("chat_id", "") or getattr(request, "user_id", ""))

    async def send(self, to_handle, text, meta=None):
        chat_id = self._sender_to_chat.get(to_handle, to_handle)
        if text: await self._dispatch_text_actions(chat_id, text)

    async def _dispatch_text_actions(self, chat_id, text):
        if not self._client: return
        actions, leftover = self._extract_actions(text)
        leftover = self._strip_thinking(leftover)
        leftover = self._strip_null_tokens(leftover).strip()
        if leftover:
            prefix = self.bot_prefix + " " if self.bot_prefix else ""
            for chunk in self._split_text(leftover):
                await self._client.send_text(chat_id, prefix + chunk)
        for action in actions:
            try:
                if action.kind == "photo": await self._client.send_photo(chat_id, action.payload)
                elif action.kind == "sticker": await self._client.send_sticker(chat_id, action.payload)
                elif action.kind == "voice": await self._client.send_voice(chat_id, action.payload)
                elif action.kind == "local_file": await self._client.send_text(chat_id, f"📎 File: {action.payload}")
            except BotCreatorApiError as e:
                logger.error("Zalo send %s error: %s", action.kind, e)

    @staticmethod
    def _extract_actions(text):
        if not text: return [], ""
        actions = []; leftover = text
        for m in _FILE_TOKEN_RE.finditer(leftover): actions.append(OutboundAction("local_file", m.group(1), m.start()))
        leftover = _FILE_TOKEN_RE.sub("", leftover)
        for m in _STICKER_TOKEN_RE.finditer(leftover): actions.append(OutboundAction("sticker", m.group(1), m.start()))
        leftover = _STICKER_TOKEN_RE.sub("", leftover)
        for m in _VOICE_TOKEN_RE.finditer(leftover): actions.append(OutboundAction("voice", m.group(1), m.start()))
        leftover = _VOICE_TOKEN_RE.sub("", leftover)
        for m in _IMAGE_TOKEN_RE.finditer(leftover): actions.append(OutboundAction("photo", m.group(1), m.start()))
        leftover = _IMAGE_TOKEN_RE.sub("", leftover)
        for m in _MARKDOWN_IMG_RE.finditer(leftover): actions.append(OutboundAction("photo", m.group(1), m.start()))
        leftover = _MARKDOWN_IMG_RE.sub("", leftover)
        for m in _URL_RE.finditer(leftover): actions.append(OutboundAction("photo", m.group(1), m.start()))
        leftover = _URL_RE.sub("", leftover)
        leftover = re.sub(r"[ \t]+", " ", leftover); leftover = re.sub(r"\n{3,}", "\n\n", leftover)
        return actions, leftover.strip()

    @staticmethod
    def _strip_thinking(text):
        if not text: return text
        text = _THINK_BLOCK_RE.sub("\n", text)
        cleaned = [l for l in text.splitlines() if l.strip().split(":")[0].strip().lower() not in _THINKING_LABELS]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned)).strip()

    @staticmethod
    def _strip_null_tokens(text):
        if not text: return text
        kept = [l for l in text.splitlines() if l.strip().lower() not in _NULL_TOKENS]
        return _LEADING_NULL_RE.sub("", "\n".join(kept)).strip()

    def _split_text(self, text):
        max_len = self.max_message_len
        if max_len <= 0 or len(text) <= max_len: return [text]
        chunks = []; rest = text
        while len(rest) > max_len:
            window = rest[:max_len]; cut = window.rfind(" ")
            if cut <= 0: cut = max_len
            chunks.append(rest[:cut].rstrip()); rest = rest[cut:].lstrip()
        if rest: chunks.append(rest)
        return chunks

    async def _before_consume_process(self, request):
        if not self.show_typing or not self._client: return
        chat_id = (getattr(request, "channel_meta", None) or {}).get("chat_id", "")
        if chat_id:
            try: await self._client.send_action(chat_id, "typing")
            except Exception: pass

    async def _on_consume_error(self, request, to_handle, error_msg):
        logger.error("Zalo consume error: %s", error_msg)
        try: await self.send(to_handle, "Xin loi, toi gap loi khi xu ly. Vui long thu lai sau.")
        except Exception: pass

    async def _on_user_follow(self, msg):
        to_handle = msg.sender_id if hasattr(msg, "sender_id") else msg.get("sender_id", "")
        if to_handle and self._client:
            try: await self._client.send_text(to_handle, "Cam on ban da quan tam! Hay gui tin nhan de bat dau.")
            except Exception: pass

    def resolve_session_id(self, sender_id, channel_meta=None):
        chat_type = (channel_meta or {}).get("chat_type", "PRIVATE")
        if chat_type.upper() == "GROUP":
            return f"{self.channel}:group:{(channel_meta or {}).get('chat_id', sender_id)}"
        return f"{self.channel}:dm:{sender_id}"

    def build_agent_request_from_native(self, native_payload):
        event = native_payload; msg = BotCreatorMessage(event)
        is_group = msg.chat_type.upper() in ("GROUP", "SUPERGROUP", "CHANNEL")
        sender_name = msg.sender_name or f"user_{msg.sender_id[:6]}"
        session_id = self.resolve_session_id(msg.sender_id, {"chat_type": msg.chat_type, "chat_id": msg.chat_id})
        text = msg.text or ""
        if is_group and text: text = self._strip_mentions(text)
        content_parts = self._zalo_to_content_parts(msg)
        if is_group and content_parts and text:
            prefix = f"[{sender_name} trong nhóm {msg.chat_id}]: "
            for part in content_parts:
                if hasattr(part, "text") and part.text: part.text = prefix + part.text; break
        return self.build_agent_request_from_user_content(
            channel_id="zalo", sender_id=msg.sender_id, session_id=session_id,
            content_parts=content_parts,
            channel_meta={"chat_id": msg.chat_id, "chat_type": msg.chat_type,
                          "sender_name": sender_name, "is_group": is_group})

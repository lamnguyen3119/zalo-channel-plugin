"""Zalo Bot Creator API Client v2 — with retry, circuit breaker, health check."""

from __future__ import annotations

import asyncio, logging, random, time
from typing import Any, Dict, List, Optional
import aiohttp

logger = logging.getLogger(__name__)

RETRYABLE_CODES = frozenset({429, 500, 502, 503, 504})
BOT_API_BASE = "https://bot-api.zaloplatforms.com/bot"

BC_EVENT_TEXT = "message.text.received"
BC_EVENT_IMAGE = "message.image.received"
BC_EVENT_STICKER = "message.sticker.received"
BC_EVENT_VOICE = "message.voice.received"
BC_EVENT_UNSUPPORTED = "message.unsupported.received"
MESSAGE_EVENTS = frozenset({BC_EVENT_TEXT, BC_EVENT_IMAGE, BC_EVENT_STICKER, BC_EVENT_VOICE, BC_EVENT_UNSUPPORTED})

class CircuitBreaker:
    def __init__(self, failure_threshold=5, recovery_timeout=60.0):
        self._threshold = failure_threshold; self._recovery = recovery_timeout
        self._failures = 0; self._last_failure_time = 0.0; self._open = False
    @property
    def is_open(self):
        if not self._open: return False
        if time.monotonic() - self._last_failure_time >= self._recovery:
            self._open = False; self._failures = 0
        return self._open
    def success(self): self._failures = 0; self._open = False
    def failure(self):
        self._failures += 1; self._last_failure_time = time.monotonic()
        if self._failures >= self._threshold: self._open = True

class ZaloUser:
    def __init__(self, data): self.user_id = str(data.get("user_id", "")); self.display_name = data.get("display_name", "")

class BotCreatorMessage:
    def __init__(self, event: dict):
        result = event.get("result", event)
        self.event_name = result.get("event_name", "")
        msg = result.get("message") or {}
        self.msg_id = str(msg.get("message_id", "")); self.text = msg.get("text", ""); self.date = int(msg.get("date", 0))
        sender = msg.get("from") or {}
        self.sender_id = str(sender.get("id", "")); self.sender_name = sender.get("display_name", ""); self.is_bot = sender.get("is_bot", False)
        chat = msg.get("chat") or {}
        self.chat_id = str(chat.get("id", self.sender_id)); self.chat_type = chat.get("chat_type", "PRIVATE")
        self.photo = msg.get("photo", ""); self.caption = msg.get("caption", "")
        self.sticker_url = msg.get("url", ""); self.sticker_id = msg.get("sticker", ""); self.voice_url = msg.get("voice_url", "")
    @property
    def is_message_event(self): return self.event_name in MESSAGE_EVENTS
    @property
    def is_group(self): return self.chat_type == "GROUP"
    @property
    def attachments(self): return []
    @property
    def sticker(self):
        if self.sticker_id or self.sticker_url: return {"id": self.sticker_id, "url": self.sticker_url}
        return None

class BotCreatorClient:
    def __init__(self, bot_token, api_base_url="", max_retries=3, base_delay=1.0):
        self._token = bot_token; self._base = f"{BOT_API_BASE}{bot_token}"
        self._session = None; self._max_retries = max_retries; self._base_delay = base_delay
        self._breaker = CircuitBreaker()

    async def _ensure_session(self):
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30),
                headers={"Content-Type": "application/json", "Accept": "application/json"})
        return self._session

    async def close(self):
        if self._session: await self._session.close(); self._session = None

    async def _request(self, method, path, json_body=None, params=None, retries=None):
        if self._breaker.is_open: raise BotCreatorApiError(-1, "Circuit breaker open", {})
        max_tries = retries if retries is not None else self._max_retries
        last_error = None
        for attempt in range(max_tries + 1):
            try:
                result = await self._do_request(method, path, json_body, params)
                self._breaker.success(); return result
            except BotCreatorApiError as e:
                last_error = e
                if e.code not in RETRYABLE_CODES and e.code >= 0: self._breaker.failure(); raise
                if attempt < max_tries:
                    await asyncio.sleep(self._base_delay * (2 ** attempt) + random.uniform(0, 0.5))
                else: self._breaker.failure(); raise
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                last_error = e
                if attempt < max_tries:
                    await asyncio.sleep(self._base_delay * (2 ** attempt) + random.uniform(0, 0.5))
                    if self._session: await self._session.close(); self._session = None
                else: self._breaker.failure(); raise BotCreatorApiError(-1, f"Network: {e}", {})
        raise last_error

    async def _do_request(self, method, path, json_body=None, params=None):
        sess = await self._ensure_session()
        url = f"{self._base}/{path.lstrip('/')}"
        if params:
            from urllib.parse import urlencode; url = f"{url}?{urlencode(params)}"
        async with sess.request(method, url, json=json_body) as resp:
            body = await resp.json()
            if not body.get("ok", False):
                raise BotCreatorApiError(body.get("error_code", -1), body.get("description", "Unknown error"), body)
            return body

    async def send_text(self, chat_id, text): return await self._request("POST", "/sendMessage", json_body={"chat_id": chat_id, "text": text})
    async def send_photo(self, chat_id, photo_url, caption=""):
        body = {"chat_id": chat_id, "photo": photo_url}
        if caption: body["caption"] = caption
        return await self._request("POST", "/sendPhoto", json_body=body)
    async def send_sticker(self, chat_id, sticker_id): return await self._request("POST", "/sendSticker", json_body={"chat_id": chat_id, "sticker": sticker_id})
    async def send_voice(self, chat_id, voice_url): return await self._request("POST", "/sendVoice", json_body={"chat_id": chat_id, "voice_url": voice_url})
    async def send_action(self, chat_id, action="typing"): return await self._request("POST", "/sendChatAction", json_body={"chat_id": chat_id, "action": action})
    async def send_image(self, chat_id, aid): return await self.send_photo(chat_id, aid)
    async def send_file(self, chat_id, token, fn="file"): return await self.send_text(chat_id, f"[File: {fn}]")
    async def send_gif(self, chat_id, aid): return await self.send_photo(chat_id, aid)
    async def get_me(self): return await self._request("GET", "/getMe")
    async def get_updates(self, offset=0, limit=100):
        result = await self._request("POST", "/getUpdates", json_body={"offset": offset, "limit": limit})
        return result.get("result", result.get("data", []))
    async def get_message(self, offset=0, limit=100): return await self.get_updates(offset=offset, limit=limit)
    async def get_webhook_info(self): return await self._request("GET", "/getWebhookInfo")
    async def ping(self):
        try: me = await self._request("GET", "/getMe", retries=1); return {"ok": True, "bot_name": me.get("bot_name", "unknown")}
        except Exception as e: return {"ok": False, "error": str(e)}
    async def webhook_status(self):
        try:
            info = await self._request("GET", "/getWebhookInfo", retries=1)
            return {"ok": True, "url": info.get("url", ""), "pending_update_count": info.get("pending_update_count", 0)}
        except Exception as e: return {"ok": False, "error": str(e)}
    async def set_webhook(self, url, secret_token=""):
        body = {"url": url}
        if secret_token: body["secret_token"] = secret_token
        return await self._request("POST", "/setWebhook", json_body=body)
    async def delete_webhook(self): return await self._request("POST", "/deleteWebhook", json_body={})
    async def get_profile(self, user_id): return ZaloUser({"user_id": user_id})
    async def upload_image_bytes(self, d, fn="image.png"): return ""
    async def upload_file_bytes(self, d, fn="document"): return ""

class BotCreatorApiError(Exception):
    def __init__(self, code, message, raw):
        self.code = code; self.message = message; self.raw = raw
        super().__init__(f"BotCreator API error {code}: {message}")

ZaloApiError = BotCreatorApiError

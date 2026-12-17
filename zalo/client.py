"""Zalo Bot API client.

Thin async wrapper over the Zalo Bot Platform REST API
(``https://bot-api.zaloplatforms.com/bot<BOT_TOKEN>/<method>``).  Covers every
public endpoint of the platform:

- bot / webhook:  ``getMe``, ``setWebhook``, ``testWebhook``, ``deleteWebhook``,
  ``getWebhookInfo``, ``getUpdates`` (long polling)
- messaging:      ``sendMessage``, ``sendPhoto``, ``sendSticker``, ``sendVoice``,
  ``sendFile``, ``sendChatAction``

Media can be passed either as a public HTTPS URL (JSON body) or as raw bytes
/ a local path (``multipart/form-data`` upload), which is what the official
API supports for ``sendPhoto``, ``sendVoice`` and ``sendFile``.

Docs: https://bot.zaloplatforms.com/en/docs/apis/sendMessage/
"""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import random
import time
from typing import Any, Dict, List, Optional, Tuple, Union

import aiohttp

logger = logging.getLogger(__name__)

BOT_API_BASE = "https://bot-api.zaloplatforms.com/bot"
BOT_API_HOSTS = ("bot-api.zaloplatforms.com", "bot-api.zapps.me")

# Zalo error codes that are worth retrying (see /en/docs/error-code/):
#   403 = internal server error "please try again later"
#   503 = system under maintenance
# 429 is NOT retryable: it means the monthly message quota is exhausted.
RETRYABLE_CODES = frozenset({403, 503})

# Inbound event names (webhook payload / getUpdates result).
EVENT_TEXT = "message.text.received"
EVENT_IMAGE = "message.image.received"
EVENT_STICKER = "message.sticker.received"
EVENT_VOICE = "message.voice.received"
EVENT_FILE = "message.file.received"
EVENT_LINK = "message.link.received"
EVENT_UNSUPPORTED = "message.unsupported.received"
MESSAGE_EVENTS = frozenset(
    {
        EVENT_TEXT,
        EVENT_IMAGE,
        EVENT_STICKER,
        EVENT_VOICE,
        EVENT_FILE,
        EVENT_LINK,
        EVENT_UNSUPPORTED,
    }
)

# Limits published by the API docs.
MAX_TEXT_LEN = 2000
MAX_CAPTION_LEN = 2000
PHOTO_UPLOAD_MAX = 10 * 1024 * 1024  # multipart upload
PHOTO_URL_MAX = 2 * 1024 * 1024  # when sending by URL
VOICE_UPLOAD_MAX = 16 * 1024 * 1024
FILE_UPLOAD_MAX = 50 * 1024 * 1024  # multipart upload
FILE_URL_MAX = 20 * 1024 * 1024  # when sending by URL

PHOTO_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
VOICE_EXTENSIONS = frozenset({".aac"})
FILE_EXTENSIONS = frozenset(
    {
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".odt", ".ods", ".odp", ".rtf", ".txt", ".csv",
        ".zip", ".rar", ".7z", ".gz",
        ".png", ".jpg", ".jpeg", ".gif", ".webp",
        ".mp3", ".m4a", ".aac", ".wav", ".mp4", ".mov",
    }
)

Upload = Union[str, bytes, Tuple[bytes, str]]


class ZaloBotApiError(Exception):
    """Error returned by (or while talking to) the Zalo Bot API."""

    def __init__(self, code: int, message: str, raw: Any = None):
        self.code = int(code or 0)
        self.message = str(message or "")
        self.raw = raw
        super().__init__(f"Zalo Bot API error {self.code}: {self.message}")

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE_CODES or self.code < 0


# Backward-compatible names used by the v2 plugin.
BotCreatorApiError = ZaloBotApiError
ZaloApiError = ZaloBotApiError


class BotCreatorMessage:
    """Normalized view of a Zalo message (webhook or ``getUpdates`` payload)."""

    def __init__(self, event: Optional[dict]):
        event = event or {}
        result = event.get("result", event)
        if isinstance(result, list):
            result = result[0] if result else {}
        self.raw: dict = result if isinstance(result, dict) else {}
        self.event_name: str = self.raw.get("event_name", "")
        msg = self.raw.get("message") or {}
        if not isinstance(msg, dict):
            msg = {}
        self.message: dict = msg
        self.message_id: str = str(msg.get("message_id", ""))
        self.message_type: str = msg.get("message_type", "")
        self.date: int = int(msg.get("date", 0) or 0)
        self.text: str = msg.get("text", "") or ""
        sender = msg.get("from") or {}
        self.sender_id: str = str(sender.get("id", "") or "")
        self.sender_name: str = sender.get("display_name", "") or ""
        self.is_bot: bool = bool(sender.get("is_bot", False))
        chat = msg.get("chat") or {}
        self.chat_id: str = str(chat.get("id", "") or self.sender_id)
        self.chat_type: str = (chat.get("chat_type") or "PRIVATE").upper()
        self.photo_url: str = msg.get("photo_url", "") or ""
        self.caption: str = msg.get("caption", "") or ""
        self.sticker_id: str = msg.get("sticker", "") or ""
        self.sticker_url: str = msg.get("sticker_url", "") or ""
        self.voice_url: str = msg.get("voice_url", "") or ""
        self.file_url: str = msg.get("file_url", "") or ""
        self.file_name: str = msg.get("file_name", "") or ""
        self.file_size: int = int(msg.get("file_size", 0) or 0)
        self.link_url: str = msg.get("link_url", "") or ""
        self.title: str = msg.get("title", "") or ""
        self.description: str = msg.get("description", "") or ""
        self.thumbnail_url: str = msg.get("thumbnail_url", "") or ""

    @property
    def is_message_event(self) -> bool:
        return self.event_name in MESSAGE_EVENTS

    @property
    def is_group(self) -> bool:
        return self.chat_type == "GROUP"


def _read_file_bytes(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


class BotCreatorClient:
    """Async client for the Zalo Bot API with retry + circuit breaker."""

    def __init__(
        self,
        bot_token: str,
        api_base_url: str = "",
        max_retries: int = 3,
        base_delay: float = 1.0,
        request_timeout: float = 30.0,
    ):
        if not bot_token:
            raise ValueError("bot_token is required")
        base = (api_base_url or "").strip().rstrip("/") or f"{BOT_API_BASE}{bot_token}"
        self._base = base if base.endswith(bot_token) else f"{base}/{bot_token}"
        self._token = bot_token
        self._session: Optional[aiohttp.ClientSession] = None
        self._max_retries = max(0, int(max_retries))
        self._base_delay = base_delay
        self._request_timeout = request_timeout
        self._failures = 0
        self._last_failure_time = 0.0
        self._open = False

    # ------------------------------------------------------------------ core

    def _session_headers(self) -> dict:
        return {"Accept": "application/json"}

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self._request_timeout),
                headers=self._session_headers(),
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        self._session = None

    @property
    def circuit_open(self) -> bool:
        if self._open and time.monotonic() - self._last_failure_time >= 60.0:
            self._open = False
            self._failures = 0
        return self._open

    def _on_success(self) -> None:
        self._failures = 0
        self._open = False

    def _on_failure(self) -> None:
        self._failures += 1
        self._last_failure_time = time.monotonic()
        if self._failures >= 5:
            self._open = True

    async def _request(
        self,
        method: str,
        path: str,
        json_body: Optional[dict] = None,
        params: Optional[dict] = None,
        data: Optional[aiohttp.FormData] = None,
        retries: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> dict:
        """Call one API method and return the parsed JSON body.

        Raises :class:`ZaloBotApiError` when ``ok`` is false (with the Zalo
        ``error_code``) or on network failure (``code < 0``).
        """
        if self.circuit_open:
            raise ZaloBotApiError(-1, "circuit breaker open (too many failures)")
        max_tries = self._max_retries if retries is None else max(0, int(retries))
        last_error: Optional[ZaloBotApiError] = None
        for attempt in range(max_tries + 1):
            try:
                body = await self._do_request(method, path, json_body, params, data, timeout)
                if not body.get("ok", False):
                    code = body.get("error_code")
                    if code in (None, 0):
                        code = -2
                    err = ZaloBotApiError(code, body.get("description") or body.get("message") or "unknown error", body)
                    if err.retryable and attempt < max_tries:
                        await self._backoff(attempt)
                        continue
                    self._on_failure()
                    raise err
                self._on_success()
                return body
            except ZaloBotApiError as exc:
                # 408 (getUpdates long-poll timeout) is a normal "no news" answer
                if exc.code == 408:
                    return {"ok": False, "error_code": 408, "description": exc.message}
                self._on_failure()
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
                last_error = ZaloBotApiError(-1, f"network error: {type(exc).__name__}: {exc}")
                if attempt < max_tries:
                    await self._backoff(attempt)
                    await self.close()  # a fresh session recovers a broken keep-alive connection
                    continue
                self._on_failure()
                raise last_error
        raise last_error or ZaloBotApiError(-1, "request failed")

    async def _backoff(self, attempt: int) -> None:
        delay = self._base_delay * (2**attempt) + random.uniform(0, 0.5)
        await asyncio.sleep(min(delay, 30.0))

    async def _do_request(
        self,
        method: str,
        path: str,
        json_body: Optional[dict],
        params: Optional[dict],
        data: Optional[aiohttp.FormData],
        timeout: Optional[float],
    ) -> dict:
        session = await self._ensure_session()
        url = f"{self._base}/{path.lstrip('/')}"
        headers = {"Accept": "application/json"}
        kwargs: Dict[str, Any] = {}
        if params:
            from urllib.parse import urlencode

            url = f"{url}?{urlencode(params)}"
        if data is not None:
            kwargs["data"] = data  # aiohttp sets the multipart Content-Type itself
        else:
            headers["Content-Type"] = "application/json"
            kwargs["json"] = json_body or {}
        if timeout:
            kwargs["timeout"] = aiohttp.ClientTimeout(total=timeout)
        async with session.request(method, url, headers=headers, **kwargs) as resp:
            raw = await resp.text()
            try:
                body = raw and json.loads(raw)
            except ValueError:
                body = None
            if not isinstance(body, dict):
                raise ZaloBotApiError(resp.status if resp.status >= 400 else -2, f"unexpected response HTTP {resp.status}: {raw[:200]}")
            return body

    # -------------------------------------------------------------- bot info

    async def get_me(self) -> dict:
        """Validate the token; returns bot id / account_name / account_type."""
        return (await self._request("POST", "/getMe")).get("result") or {}

    async def ping(self) -> dict:
        try:
            me = await self._request("POST", "/getMe", retries=1)
            return {"ok": True, "bot": me.get("result") or {}}
        except Exception as exc:  # noqa: BLE001 - health probe must never raise
            return {"ok": False, "error": str(exc)}

    # -------------------------------------------------------------- webhook

    async def set_webhook(self, url: str, secret_token: str) -> dict:
        """Register *url*. Returns ``result`` incl. the live ``verification``."""
        return (await self._request("POST", "/setWebhook", {"url": url, "secret_token": secret_token})).get("result") or {}

    async def get_webhook_info(self) -> dict:
        return (await self._request("POST", "/getWebhookInfo")).get("result") or {}

    async def test_webhook(self) -> dict:
        return (await self._request("POST", "/testWebhook")).get("result") or {}

    async def delete_webhook(self) -> dict:
        return (await self._request("POST", "/deleteWebhook", {})).get("result") or {}

    async def webhook_status(self) -> dict:
        try:
            info = await self.get_webhook_info()
            return {"ok": True, "url": info.get("url", ""), "updated_at": info.get("updated_at", 0)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    # ----------------------------------------------------------- getUpdates

    async def get_updates(self, timeout: int = 30, request_timeout: Optional[float] = None) -> Optional[dict]:
        """Long-poll one event. Returns ``None`` when nothing arrived (408).

        Zalo's ``getUpdates`` returns a single event object, has no ``offset``
        and stops working once a webhook is registered.
        """
        wait = max(0, int(timeout))
        try:
            body = await self._request(
                "POST",
                "/getUpdates",
                {"timeout": wait},
                retries=0,
                timeout=request_timeout if request_timeout is not None else wait + 15.0,
            )
        except ZaloBotApiError as exc:
            if exc.code == 408:
                return None
            raise
        if not body.get("ok", False):
            return None
        result = body.get("result")
        return result if isinstance(result, dict) and result else None

    # ------------------------------------------------------------ sending

    async def send_text(self, chat_id: str, text: str, parse_mode: str = "") -> dict:
        body: Dict[str, Any] = {"chat_id": chat_id, "text": text}
        if parse_mode:
            body["parse_mode"] = parse_mode
        return (await self._request("POST", "/sendMessage", body)).get("result") or {}

    async def send_photo(self, chat_id: str, photo: Upload, caption: str = "") -> dict:
        form = await self._media_form("photo", photo, PHOTO_EXTENSIONS, PHOTO_UPLOAD_MAX)
        form.add_field("chat_id", str(chat_id))
        if caption:
            form.add_field("caption", caption[:MAX_CAPTION_LEN])
        return (await self._request("POST", "/sendPhoto", data=form, timeout=60.0)).get("result") or {}

    async def send_sticker(self, chat_id: str, sticker_id: str) -> dict:
        body = {"chat_id": chat_id, "sticker": sticker_id}
        return (await self._request("POST", "/sendSticker", body)).get("result") or {}

    async def send_voice(self, chat_id: str, voice: Upload) -> dict:
        form = await self._media_form("voice", voice, VOICE_EXTENSIONS, VOICE_UPLOAD_MAX)
        form.add_field("chat_id", str(chat_id))
        return (await self._request("POST", "/sendVoice", data=form, timeout=60.0)).get("result") or {}

    async def send_file(self, chat_id: str, file: Upload, file_name: str = "", caption: str = "") -> dict:
        form = await self._media_form("file", file, FILE_EXTENSIONS, FILE_UPLOAD_MAX, file_name=file_name)
        form.add_field("chat_id", str(chat_id))
        if file_name:
            form.add_field("file_name", os.path.basename(file_name)[:255])
        if caption:
            form.add_field("caption", caption[:MAX_CAPTION_LEN])
        return (await self._request("POST", "/sendFile", data=form, timeout=120.0)).get("result") or {}

    async def send_action(self, chat_id: str, action: str = "typing") -> dict:
        return (await self._request("POST", "/sendChatAction", {"chat_id": chat_id, "action": action})).get("result") or {}

    # ------------------------------------------------------------- uploads

    @staticmethod
    def is_local_path(value: str) -> bool:
        if not isinstance(value, str):
            return True
        if value.startswith(("http://", "https://")):
            return False
        if value.startswith("file://"):
            return True
        # bare URLs (example.com/a.png) are also remote; everything else is a path
        return "://" not in value and not value.startswith(("data:", "bot/", "sticker:"))

    async def _media_form(
        self,
        field: str,
        value: Upload,
        allowed_ext: frozenset,
        max_bytes: int,
        file_name: str = "",
    ) -> aiohttp.FormData:
        """Build a multipart form; a URL becomes a plain field, bytes/path a file part."""
        form = aiohttp.FormData()
        if isinstance(value, str) and not self.is_local_path(value):
            form.add_field(field, value)
            return form
        data, name = await self._read_upload(value, file_name)
        ext = os.path.splitext(name)[1].lower()
        if allowed_ext and ext not in allowed_ext:
            raise ZaloBotApiError(-3, f"unsupported {field} format '{ext or name}': allowed {sorted(allowed_ext)}")
        if len(data) > max_bytes:
            raise ZaloBotApiError(-3, f"{field} too large: {len(data)} bytes > {max_bytes}")
        content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        form.add_field(field, data, filename=name, content_type=content_type)
        return form

    @staticmethod
    async def _read_upload(value: Upload, file_name: str = "") -> Tuple[bytes, str]:
        if isinstance(value, (bytes, bytearray)):
            return bytes(value), file_name or "upload.bin"
        if isinstance(value, tuple):
            return bytes(value[0]), value[1] or file_name or "upload.bin"
        path = os.path.expanduser(str(value).replace("file://", "", 1))
        if not os.path.isfile(path):
            raise ZaloBotApiError(-3, f"file not found: {path}")
        data = await asyncio.to_thread(_read_file_bytes, path)
        return data, file_name or os.path.basename(path)

    async def download(self, url: str, max_bytes: int = FILE_UPLOAD_MAX) -> Tuple[bytes, str]:
        """Download an inbound media URL (file_url expires quickly — fetch at once)."""
        if not str(url).startswith(("http://", "https://")):
            raise ZaloBotApiError(-3, f"refusing to download non-http url: {url!r}")
        session = await self._ensure_session()
        timeout = aiohttp.ClientTimeout(total=60.0)
        async with session.get(url, timeout=timeout) as resp:
            resp.raise_for_status()
            data = await resp.read()
        if len(data) > max_bytes:
            raise ZaloBotApiError(-3, f"download too large: {len(data)} bytes")
        name = os.path.basename(str(url).split("?")[0]) or "download.bin"
        return data, name

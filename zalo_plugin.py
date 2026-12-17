"""Zalo Channel Plugin — Entry Point v2.2 with auto-reconnect on restart."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from types import SimpleNamespace
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

from .zalo import ZaloChannel

# ── Monkey-patch: whitelist Zalo webhook from QwenPaw auth middleware ──
# Without this, POST /api/plugin/zalo/webhook gets 401 after every restart
# because QwenPaw's AuthMiddleware blocks routes under /api/ by default.
try:
    from qwenpaw.app import auth as _auth_mod
    _zp = "/api/plugin/zalo/webhook"
    if _zp not in _auth_mod._PUBLIC_PREFIXES:
        _auth_mod._PUBLIC_PREFIXES = _auth_mod._PUBLIC_PREFIXES + (_zp,)
        logger.info("Zalo: webhook path whitelisted in auth middleware")
except Exception:
    pass  # auth module not ready yet — will retry in register()

CONFIG_FIELDS: List[Dict[str, Any]] = [
    {"name": "mode", "label": {"en": "Operation Mode", "vi": "Chế độ Hoạt động", "zh": "运行模式"},
     "type": "select", "required": True, "default": "webhook", "options": ["polling", "webhook"]},
    {"name": "bot_token", "label": {"en": "Bot Token", "vi": "Token Bot", "zh": "机器人令牌"},
     "type": "password", "required": True},
    {"name": "secret_token", "label": {"en": "Secret Token", "vi": "Token Bí mật", "zh": "密钥令牌"},
     "type": "password", "required": False},
    {"name": "poll_interval", "label": {"en": "Poll Interval (s)", "vi": "Khoảng Poll", "zh": "轮询间隔"},
     "type": "number", "required": False, "default": 30},
    {"name": "max_retries", "label": {"en": "Max Retries", "vi": "Thử lại tối đa", "zh": "最大重试"},
     "type": "number", "required": False, "default": 3},
    {"name": "max_message_len", "label": {"en": "Max Message Length", "vi": "Độ dài tối đa", "zh": "最大长度"},
     "type": "number", "required": False, "default": 2000},
    {"name": "show_typing", "label": {"en": "Show Typing", "vi": "Hiện đang nhập", "zh": "输入中"},
     "type": "switch", "required": False, "default": True},
    {"name": "bot_prefix", "label": {"en": "Bot Prefix", "vi": "Tiền tố Bot", "zh": "前缀"},
     "type": "text", "required": False},
    # v2 fields
    {"name": "auto_reconnect", "label": {"en": "Auto Reconnect", "vi": "Tự động Kết nối lại", "zh": "自动重连"},
     "type": "switch", "required": False, "default": True},
    {"name": "health_check_interval", "label": {"en": "Health Check (s)", "vi": "Kiểm tra (s)", "zh": "健康检查"},
     "type": "number", "required": False, "default": 300},
    {"name": "group_monitor_mode", "label": {"en": "Group Monitor", "vi": "Giám sát Nhóm", "zh": "群组监控"},
     "type": "select", "required": False, "default": "loud", "options": ["loud", "silent", "mention_only"]},
    {"name": "rate_limit_max", "label": {"en": "Rate Limit", "vi": "Giới hạn Tốc độ", "zh": "速率限制"},
     "type": "number", "required": False, "default": 30},
]


def _load_config() -> dict:
    token = os.getenv("ZALO_BOT_TOKEN", "")
    if token:
        return {"bot_token": token, "mode": os.getenv("ZALO_MODE", "webhook"),
                "secret_token": os.getenv("ZALO_SECRET_TOKEN", ""),
                "poll_interval": int(os.getenv("ZALO_POLL_INTERVAL", "30")),
                "max_retries": int(os.getenv("ZALO_MAX_RETRIES", "3")),
                "max_message_len": int(os.getenv("ZALO_MAX_MSG_LEN", "2000")),
                "show_typing": os.getenv("ZALO_SHOW_TYPING", "true").lower() != "false",
                "bot_prefix": "", "enabled": True}
    try:
        ws = os.environ.get("QWENPAW_WORKSPACE", "/root/.qwenpaw/workspaces/default")
        with open(f"{ws}/agent.json") as f:
            return json.load(f).get("channels", {}).get("zalo", {})
    except Exception:
        return {}


def _get_real_process():
    """Try every known way to obtain the real QwenPaw process handler."""
    # Method 1: try qwenpaw.app.process (v2.x)
    try:
        from qwenpaw.app.process import get_current_process
        process = get_current_process()
        if process is not None:
            logger.info("Zalo: got process via get_current_process()")
            return process
    except Exception:
        logger.debug("Zalo: get_current_process() not available")

    # Method 2: try agent_runtime.process
    try:
        from qwenpaw.app.agent_runtime import ProcessHandler
        from qwenpaw.runtime.builder import get_or_create_runtime
        runtime = get_or_create_runtime()
        process = getattr(runtime, "process", None)
        if process is not None:
            logger.info("Zalo: got process via runtime.process")
            return process
    except Exception:
        logger.debug("Zalo: runtime.process not available")

    # Method 3: try api._process (passed during register)
    try:
        from qwenpaw.plugins.api import PluginApi
    except Exception:
        pass

    logger.warning("Zalo: no real process available yet, will retry via startup hook")
    return None


class ZaloPlugin:
    """Zalo Channel Plugin with robust auto-initialization.

    On QwenPaw startup, the plugin first tries to bind a real process.
    If the process isn't ready yet (common during cold boot), it registers
    a startup hook that retries with exponential backoff until the process
    is available — then creates and starts the channel with full health
    check and auto-reconnect enabled.
    """

    _retry_count = 0
    _max_retries = 10

    def register(self, api) -> None:
        logger.info("Zalo plugin v2.2: registering")

        # ── Whitelist Zalo webhook from QwenPaw auth middleware ──
        try:
            from qwenpaw.app import auth
            _zp = "/api/plugin/zalo/webhook"
            if _zp not in auth._PUBLIC_PREFIXES:
                auth._PUBLIC_PREFIXES = auth._PUBLIC_PREFIXES + (_zp,)
                logger.info("Zalo: webhook whitelisted in auth middleware ✓")
        except Exception:
            pass

        api.register_channel(
            channel_class=ZaloChannel, label="Zalo",
            description="Connect QwenPaw to Zalo via Bot Creator. v2.2: auto-bind process on restart, retry with backoff.",
            config_fields=CONFIG_FIELDS, icon="zalo",
            doc_url={"en": "https://bot.zapps.me/docs/", "vi": "https://bot.zapps.me/docs/", "zh": "https://bot.zapps.me/docs/"})
        api.register_http_router(router=ZaloChannel.get_webhook_router(), prefix="/plugin/zalo", tags=["Zalo"])

        # Try immediate init — if process not ready, schedule retry via startup hook
        self._api = api
        self._init_or_schedule()

        logger.info("Zalo plugin v2.2: registered (init %s)", "done" if ZaloChannel._active_channel else "deferred")

    def _init_or_schedule(self):
        """Try to initialise now; if process not available, register a startup hook."""
        if self._try_init_active_channel():
            return

        # Process not ready — register a startup hook for deferred retry
        self._register_startup_hook()

    def _register_startup_hook(self):
        """Register a startup hook that retries channel init with backoff."""
        async def on_launch():
            logger.info("Zalo startup hook: retrying channel init...")
            delay = 2
            for attempt in range(1, self._max_retries + 1):
                if ZaloChannel._active_channel is not None:
                    logger.info("Zalo startup hook: channel already active, skipping")
                    return
                if self._try_init_active_channel():
                    return
                logger.warning("Zalo startup hook: attempt %d/%d failed, retrying in %ds",
                               attempt, self._max_retries, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
            logger.error("Zalo startup hook: all %d retries exhausted, channel NOT initialised",
                         self._max_retries)

        try:
            self._api.register_startup_hook(
                hook_name="zalo_deferred_init",
                callback=on_launch,
                priority=50)
            logger.info("Zalo: registered startup hook for deferred init")
        except Exception as e:
            logger.error("Zalo: failed to register startup hook: %s", e)

    def _try_init_active_channel(self) -> bool:
        """Try to create and start the Zalo channel. Returns True on success."""
        cfg = _load_config()
        if not cfg.get("enabled"):
            logger.info("Zalo: disabled in config")
            return True  # not an error, just disabled

        token = cfg.get("bot_token", "")
        if not token:
            logger.warning("Zalo: no bot_token configured")
            return True  # not an error, just not configured

        process = _get_real_process()
        if process is None:
            logger.debug("Zalo: real process not available yet (attempt %d)", self._retry_count + 1)
            self._retry_count += 1
            return False

        mode = cfg.get("mode", "webhook")
        config = SimpleNamespace(
            mode=mode, bot_token=token, secret_token=cfg.get("secret_token", ""),
            poll_interval=int(cfg.get("poll_interval", 30)), max_retries=int(cfg.get("max_retries", 3)),
            max_message_len=int(cfg.get("max_message_len", 2000)), api_base_url="",
            show_typing=bool(cfg.get("show_typing", True)), require_mention=False,
            dm_policy="open", group_policy="open", bot_prefix=cfg.get("bot_prefix", ""),
            show_tool_calls=False, show_tool_results=False, show_thinking=False,
            auto_reconnect=bool(cfg.get("auto_reconnect", True)),
            health_check_interval=int(cfg.get("health_check_interval", 300)),
            group_monitor_mode=cfg.get("group_monitor_mode", "loud"),
            rate_limit_max=int(cfg.get("rate_limit_max", 30)),
            rate_limit_window=60.0)

        channel = ZaloChannel.from_config(process=process, config=config)
        self._channel = channel
        ZaloChannel._active_channel = channel

        # Schedule start() in the running event loop
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                asyncio.create_task(self._start_channel(channel))
            else:
                loop.run_until_complete(channel.start())
        except RuntimeError:
            # No loop available — create a task later
            asyncio.get_event_loop().call_soon(
                lambda: asyncio.ensure_future(self._start_channel(channel))
            )

        logger.info("Zalo: channel created, starting in background")
        return True

    @staticmethod
    async def _start_channel(channel):
        """Start the channel with error handling."""
        try:
            await channel.start()
            logger.info("Zalo: channel started successfully ✓")
        except Exception as e:
            logger.error("Zalo: channel start failed: %s", e)
            # Even if start fails, the channel instance exists and webhook will
            # still work for incoming messages (just sending may fail)


plugin = ZaloPlugin()

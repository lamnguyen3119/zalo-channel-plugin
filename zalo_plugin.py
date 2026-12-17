"""Zalo Channel Plugin — entry point for QwenPaw 2.3.x.

The plugin only *registers* things; QwenPaw's ``ChannelManager`` owns the
channel lifecycle: it instantiates ``ZaloChannel.from_config(process=...)``
from the settings saved in the Console, then calls ``start()`` / ``stop()``.
No process lookup or startup hook is needed.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from .zalo import ZaloChannel

logger = logging.getLogger(__name__)

WEBHOOK_PATH = "/api/plugin/zalo/webhook"

CONFIG_FIELDS: List[Dict[str, Any]] = [
    {
        "name": "bot_token",
        "label": {"en": "Bot Token", "vi": "Token Bot", "zh": "机器人令牌"},
        "type": "password",
        "required": True,
        "help": {"en": "From Zalo Bot Creator → Tools → Bot Token", "vi": "Zalo Bot Creator → Công cụ → Token Bot"},
    },
    {
        "name": "mode",
        "label": {"en": "Receive Mode", "vi": "Chế độ nhận tin", "zh": "接收模式"},
        "type": "select",
        "required": True,
        "default": "webhook",
        "options": ["webhook", "polling"],
        "help": {
            "en": "webhook: Zalo pushes to /api/plugin/zalo/webhook (needs a public URL). polling: getUpdates long-poll, no public URL needed.",
            "vi": "webhook: Zalo đẩy sự kiện về /api/plugin/zalo/webhook (cần URL công khai). polling: getUpdates, không cần URL công khai.",
        },
    },
    {
        "name": "secret_token",
        "label": {"en": "Webhook Secret", "vi": "Mã bí mật Webhook", "zh": "Webhook 密钥"},
        "type": "password",
        "required": False,
        "help": {"en": "Optional; if set, requests must carry X-Bot-Api-Secret-Token.", "vi": "Tùy chọn; nếu đặt, request phải kèm header X-Bot-Api-Secret-Token."},
    },
    {
        "name": "webhook_url",
        "label": {"en": "Public Webhook URL", "vi": "URL Webhook công khai", "zh": "公网 Webhook 地址"},
        "type": "text",
        "required": False,
        "help": {"en": "If set, the channel calls setWebhook with this URL on start (e.g. https://host:8088/api/plugin/zalo/webhook).", "vi": "Nếu đặt, channel sẽ gọi setWebhook với URL này khi khởi động."},
    },
    {"name": "poll_interval", "label": {"en": "Poll Timeout (s)", "vi": "Timeout poll (s)", "zh": "轮询超时"}, "type": "number", "required": False, "default": 30},
    {"name": "max_retries", "label": {"en": "Max Retries", "vi": "Số lần thử lại", "zh": "最大重试"}, "type": "number", "required": False, "default": 3},
    {"name": "max_message_len", "label": {"en": "Max Message Length", "vi": "Độ dài tin nhắn tối đa", "zh": "最大消息长度"}, "type": "number", "required": False, "default": 2000},
    {"name": "show_typing", "label": {"en": "Show Typing", "vi": "Hiện đang nhập", "zh": "输入中"}, "type": "switch", "required": False, "default": True},
    {"name": "enable_markdown", "label": {"en": "Rich Formatting (Markdown→HTML)", "vi": "Định dạng rich text", "zh": "富文本格式"}, "type": "switch", "required": False, "default": True},
    {"name": "download_inbound_media", "label": {"en": "Download Inbound Media", "vi": "Tải media đầu vào", "zh": "下载入站媒体"}, "type": "switch", "required": False, "default": False},
    {"name": "require_mention", "label": {"en": "Require @mention in Groups", "vi": "Yêu cầu @mention trong nhóm", "zh": "群内需 @机器人"}, "type": "switch", "required": False, "default": False},
    {"name": "dm_policy", "label": {"en": "DM Policy", "vi": "Chính sách chat riêng", "zh": "私聊策略"}, "type": "select", "required": False, "default": "open", "options": ["open", "allowlist", "denylist"]},
    {"name": "group_policy", "label": {"en": "Group Policy", "vi": "Chính sách nhóm", "zh": "群组策略"}, "type": "select", "required": False, "default": "open", "options": ["open", "allowlist", "denylist"]},
    {"name": "rate_limit_max", "label": {"en": "Rate Limit (msgs / window)", "vi": "Giới hạn tốc độ", "zh": "速率限制"}, "type": "number", "required": False, "default": 30},
    {"name": "bot_prefix", "label": {"en": "Bot Prefix", "vi": "Tiền tố Bot", "zh": "前缀"}, "type": "text", "required": False},
]


class ZaloPlugin:
    def register(self, api) -> None:
        # QwenPaw's auth middleware protects everything under /api/; the
        # webhook is called by Zalo's servers and must stay public.
        try:
            from qwenpaw.app import auth as _auth

            if WEBHOOK_PATH not in _auth._PUBLIC_PREFIXES:
                _auth._PUBLIC_PREFIXES = _auth._PUBLIC_PREFIXES + (WEBHOOK_PATH,)
        except Exception:  # noqa: BLE001
            logger.debug("Zalo: auth middleware not patched")

        api.register_channel(
            channel_class=ZaloChannel,
            label="Zalo",
            description="Connect QwenPaw to Zalo via Bot Creator — text, photos, stickers, voice, files; webhook or polling.",
            config_fields=CONFIG_FIELDS,
            icon="zalo",
            doc_url={
                "en": "https://bot.zaloplatforms.com/en/docs/",
                "vi": "https://bot.zaloplatforms.com/en/docs/",
                "zh": "https://bot.zaloplatforms.com/en/docs/",
            },
        )
        api.register_http_router(router=ZaloChannel.get_webhook_router(), prefix="/plugin/zalo", tags=["Zalo"])
        logger.info("Zalo plugin: registered channel + webhook router")


plugin = ZaloPlugin()

# Zalo Channel Plugin for QwenPaw

Kênh Zalo cho QwenPaw 2.3+, dùng trực tiếp **Zalo Bot API** (không phụ thuộc webhook trung gian).

- **Phiên bản:** 2.3.1 · **QwenPaw:** ≥ 2.3.0 · **Tác giả:** [lamnguyen3119](https://github.com/lamnguyen3119)
- [English](#english)

## Tính năng

| | |
|---|---|
| **Nhận tin** | webhook (có kiểm tra `X-Bot-Api-Secret-Token`) hoặc polling `getUpdates` |
| **Loại tin** | text, ảnh, sticker, voice, file, link, caption |
| **Gửi tin** | text (Markdown → HTML Zalo), ảnh (URL hoặc upload file), sticker, voice (`aac`), file |
| **Nhóm** | lọc theo `@mention`, tiền tố tên người gửi, session riêng cho từng nhóm |
| **Vận hành** | tự chia tin > 2000 ký tự, typing indicator, rate limit, retry + backoff, `health_check` |

## Cài đặt

```bash
qwenpaw plugins install https://github.com/lamnguyen3119/zalo-channel-plugin
# hoặc từ thư mục local:
qwenpaw plugins install /duong-dan/zalo-channel-plugin
```

Khởi động lại QwenPaw, vào **Console → Channels → Zalo**, dán token và lưu.

## Lấy Bot Token

1. Vào [Zalo Bot Creator](https://bot.zaloplatforms.com) → tạo bot.
2. Mở bot → **Tools** → sao chép **Bot Token**.

## Cấu hình

| Trường | Mặc định | Ý nghĩa |
|---|---|---|
| `bot_token` | — | **Bắt buộc.** Token từ Zalo Bot Creator |
| `mode` | `webhook` | `webhook` (cần URL công khai) hoặc `polling` |
| `webhook_url` | — | Nếu đặt, plugin tự gọi `setWebhook` khi start (vd `https://host:8088/api/plugin/zalo/webhook`) |
| `secret_token` | — | Nếu đặt, webhook phải gửi kèm header `X-Bot-Api-Secret-Token` |
| `poll_interval` | `30` | Timeout long-poll `getUpdates` (giây) |
| `max_retries` | `3` | Số lần thử lại khi API lỗi |
| `max_message_len` | `2000` | Độ dài tối đa mỗi tin |
| `show_typing` | `true` | Hiện trạng thái "đang nhập" |
| `enable_markdown` | `true` | Chuyển Markdown → HTML của Zalo |
| `download_inbound_media` | `false` | Tải media đầu vào về máy |
| `require_mention` | `false` | Trong nhóm chỉ trả lời khi có `@mention` |
| `dm_policy` / `group_policy` | `open` | `open` · `allowlist` · `denylist` |
| `rate_limit_max` | `30` | Số tin tối đa / cửa sổ 60 giây |
| `bot_prefix` | — | Tiền tố thêm vào đầu tin trả lời |

### Webhook vs Polling

- **Webhook** — Zalo gửi sự kiện tới `POST /api/plugin/zalo/webhook`. Cần URL công khai (reverse proxy). Đặt `webhook_url` + `secret_token` để plugin tự đăng ký.
- **Polling** — plugin gọi `getUpdates`. Không cần URL công khai, phù hợp máy chạy nội bộ / thử nghiệm. Lưu ý: webhook và polling không thể bật cùng lúc — plugin tự gọi `deleteWebhook` khi chạy polling.

## Cấu trúc

```
zalo_plugin.py      Đăng ký channel, router webhook, config schema
zalo/channel.py     ZaloChannel — nhận/gửi tin, format HTML, typing, rate limit
zalo/client.py      BotCreatorClient — client đầy đủ Zalo Bot API
tests/smoke_test.py Kiểm thử offline (không cần token/mạng)
```

## Giấy phép

MIT — xem [LICENSE](LICENSE).

---

<a id="english"></a>

# English

Zalo channel for QwenPaw 2.3+, built directly on the **Zalo Bot API**.

**Version:** 2.3.1 · **QwenPaw:** ≥ 2.3.0 · **Author:** [lamnguyen3119](https://github.com/lamnguyen3119)

## Features

- **Inbound:** webhook (with `X-Bot-Api-Secret-Token` check) or `getUpdates` polling; text, photo, sticker, voice, file, link.
- **Outbound:** text (Markdown → Zalo HTML), photo (URL or uploaded file), sticker, voice (`.aac`), file.
- **Groups:** `@mention` filtering, sender-name prefix, per-group session.
- **Operations:** automatic 2000-char splitting, typing indicator, rate limit, retry/backoff, `health_check`.

## Install

```bash
qwenpaw plugins install https://github.com/lamnguyen3119/zalo-channel-plugin
```

Restart QwenPaw → **Console → Channels → Zalo** → paste the Bot Token → save.

## Configuration

See the table above (`bot_token`, `mode`, `webhook_url`, `secret_token`, `poll_interval`, `max_retries`, `max_message_len`, `show_typing`, `enable_markdown`, `download_inbound_media`, `require_mention`, `dm_policy`/`group_policy`, `rate_limit_max`, `bot_prefix`).

- **Webhook:** `POST /api/plugin/zalo/webhook`, needs a public URL; set `webhook_url` so the plugin registers it on start.
- **Polling:** calls `getUpdates`; no public URL required. Webhook and polling are mutually exclusive — polling calls `deleteWebhook` first.

## License

MIT — see [LICENSE](LICENSE).

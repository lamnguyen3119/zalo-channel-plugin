# Zalo Channel Plugin for QwenPaw

<p align="center">
  <b>🇻🇳 Tiếng Việt</b> &nbsp;|&nbsp;
  <a href="#english">🇬🇧 English</a> &nbsp;|&nbsp;
  <a href="#中文">🇨🇳 中文</a>
</p>

Kết nối QwenPaw với **Zalo** thông qua Zalo Bot Creator API. Hỗ trợ webhook & polling, tự động reconnect, giám sát nhóm, rate limiting, và hiển thị typing indicator.

> **Tác giả:** [lamnguyen3119](https://github.com/lamnguyen3119) &nbsp;|&nbsp; **Phiên bản:** 2.3.1 &nbsp;|&nbsp; **QwenPaw:** ≥ 2.3.0

---

## 🇻🇳 Tính Năng

| Tính năng | Mô tả |
|-----------|-------|
| 🔄 **Webhook & Polling** | Hỗ trợ cả 2 chế độ nhận tin nhắn từ Zalo |
| 🔁 **Tự động Reconnect** | Tự kết nối lại sau khi restart VPS/QwenPaw |
| 👥 **Giám sát Nhóm** | 3 chế độ: `loud` (đầy đủ), `silent` (ghi log), `mention_only` |
| ⚡ **Rate Limiting** | Giới hạn tốc độ gửi tin để tránh spam |
| ⌨️ **Typing Indicator** | Hiển thị "đang nhập..." khi bot xử lý |
| 🖼️ **Gửi Ảnh/Sticker** | Hỗ trợ ảnh, sticker, voice qua magic token |
| 🩺 **Health Check** | Tự động kiểm tra sức khỏe kết nối định kỳ |
| 🛡️ **Bypass Auth** | Tự động whitelist webhook khỏi QwenPaw auth middleware |

---

## 🇻🇳 Cài Đặt

### Yêu cầu

- QwenPaw ≥ 2.0.0
- Python ≥ 3.10
- Tài khoản Zalo OA (Official Account) đã đăng ký Bot Creator

### Bước 1: Tải plugin

```bash
cd /root/.qwenpaw/plugins
git clone https://github.com/lamnguyen3119/zalo-channel-plugin.git zalo-channel
```

### Bước 2: Cài dependencies

```bash
/root/.qwenpaw/venv/bin/pip install aiohttp fastapi
```

### Bước 3: Restart QwenPaw

```bash
systemctl restart qwenpaw
```

### Bước 4: Lấy Bot Token từ Zalo

1. Truy cập [Zalo Bot Creator](https://bot.zapps.me/)
2. Tạo bot mới hoặc chọn bot hiện có
3. Vào **Cài đặt** → **Thông tin Bot** → Sao chép **Bot Token**
4. Vào **Webhook** → Nhập URL webhook của bạn:
   ```
   https://your-domain.com/api/plugin/zalo/webhook
   ```
5. *(Tùy chọn)* Tạo **Secret Token** để xác thực webhook

### Bước 5: Cấu hình trong QwenPaw

1. Mở QwenPaw Web UI
2. Vào **Settings** → **Channels** → **Zalo**
3. Điền Bot Token và các thiết lập
4. Bật channel → **Save**

---

## 🇻🇳 Cấu Hình

| Trường | Loại | Mặc định | Mô tả |
|--------|------|----------|-------|
| `mode` | select | `webhook` | Chế độ: `webhook` hoặc `polling` |
| `bot_token` | password | *(bắt buộc)* | Bot Token từ Zalo Bot Creator |
| `secret_token` | password | — | Secret token xác thực webhook |
| `poll_interval` | number | `30` | Khoảng thời gian poll (giây) |
| `max_retries` | number | `3` | Số lần thử lại tối đa |
| `max_message_len` | number | `2000` | Độ dài tối đa mỗi tin nhắn |
| `show_typing` | switch | `true` | Hiển thị "đang nhập..." |
| `auto_reconnect` | switch | `true` | Tự động kết nối lại |
| `health_check_interval` | number | `300` | Kiểm tra sức khỏe (giây) |
| `group_monitor_mode` | select | `loud` | Chế độ nhóm: `loud`, `silent`, `mention_only` |
| `rate_limit_max` | number | `30` | Số tin nhắn tối đa / phút |

---

## 🇻🇳 Cấu Hình Qua Biến Môi Trường

```bash
export ZALO_BOT_TOKEN="your_bot_token_here"
export ZALO_MODE="webhook"
export ZALO_SECRET_TOKEN="your_secret_token"
```

---

## 🇻🇳 Magic Token (Gửi Media)

Dùng trong tin nhắn trả lời để gửi ảnh, sticker, voice:

| Token | Chức năng |
|-------|-----------|
| `[IMAGE: url]` | Gửi ảnh |
| `[STICKER: id]` | Gửi sticker |
| `[VOICE: url]` | Gửi tin nhắn thoại |
| `[FILE: path]` | Gửi file (hiển thị tên file) |

---

## 🇻🇳 Khắc Phục Sự Cố

### Webhook trả về 401

Plugin đã tự động whitelist webhook khỏi auth middleware. Nếu vẫn gặp 401:

```bash
systemctl restart qwenpaw
```

### Plugin không load

```bash
journalctl -u qwenpaw --since "5 min ago" --no-pager | grep -i zalo
```

---

## 🇻🇳 Giấy Phép

MIT License

---

<a name="english"></a>

## 🇬🇧 English

Connect QwenPaw to **Zalo** via the Zalo Bot Creator API. Supports webhook & polling, auto-reconnect, group monitoring, rate limiting, and typing indicators.

> **Author:** [lamnguyen3119](https://github.com/lamnguyen3119) &nbsp;|&nbsp; **Version:** 2.3.1 &nbsp;|&nbsp; **QwenPaw:** ≥ 2.3.0

---

## 🇬🇧 Features

| Feature | Description |
|---------|-------------|
| 🔄 **Webhook & Polling** | Supports both message receiving modes |
| 🔁 **Auto Reconnect** | Automatically reconnects after VPS/QwenPaw restart |
| 👥 **Group Monitoring** | 3 modes: `loud` (full), `silent` (log only), `mention_only` |
| ⚡ **Rate Limiting** | Prevents spam with configurable rate limits |
| ⌨️ **Typing Indicator** | Shows "typing..." while the bot processes |
| 🖼️ **Image/Sticker Sending** | Send images, stickers, and voice via magic tokens |
| 🩺 **Health Check** | Periodic connection health monitoring |
| 🛡️ **Auth Bypass** | Auto-whitelists webhook from QwenPaw auth middleware |

---

## 🇬🇧 Installation

### Prerequisites

- QwenPaw ≥ 2.0.0
- Python ≥ 3.10
- A Zalo OA account registered with Bot Creator

### Step 1: Download the plugin

```bash
cd /root/.qwenpaw/plugins
git clone https://github.com/lamnguyen3119/zalo-channel-plugin.git zalo-channel
```

### Step 2: Install dependencies

```bash
/root/.qwenpaw/venv/bin/pip install aiohttp fastapi
```

### Step 3: Restart QwenPaw

```bash
systemctl restart qwenpaw
```

### Step 4: Get your Bot Token from Zalo

1. Go to [Zalo Bot Creator](https://bot.zapps.me/)
2. Create a new bot or select an existing one
3. Go to **Settings** → **Bot Info** → Copy **Bot Token**
4. Go to **Webhook** → Enter your webhook URL:
   ```
   https://your-domain.com/api/plugin/zalo/webhook
   ```
5. *(Optional)* Generate a **Secret Token** for webhook verification

### Step 5: Configure in QwenPaw

1. Open QwenPaw Web UI
2. Go to **Settings** → **Channels** → **Zalo**
3. Enter Bot Token and preferences
4. Enable the channel → **Save**

---

## 🇬🇧 Configuration

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `mode` | select | `webhook` | Mode: `webhook` or `polling` |
| `bot_token` | password | *(required)* | Bot Token from Zalo Bot Creator |
| `secret_token` | password | — | Webhook verification secret token |
| `poll_interval` | number | `30` | Polling interval (seconds) |
| `max_retries` | number | `3` | Maximum retry attempts |
| `max_message_len` | number | `2000` | Max message length per chunk |
| `show_typing` | switch | `true` | Show "typing..." indicator |
| `auto_reconnect` | switch | `true` | Auto reconnect on failure |
| `health_check_interval` | number | `300` | Health check interval (seconds) |
| `group_monitor_mode` | select | `loud` | Group mode: `loud`, `silent`, `mention_only` |
| `rate_limit_max` | number | `30` | Max messages per minute |

---

## 🇬🇧 Environment Variables

```bash
export ZALO_BOT_TOKEN="your_bot_token_here"
export ZALO_MODE="webhook"
export ZALO_SECRET_TOKEN="your_secret_token"
```

---

## 🇬🇧 Magic Tokens (Media Sending)

Use in reply messages to send images, stickers, and voice:

| Token | Function |
|-------|----------|
| `[IMAGE: url]` | Send an image |
| `[STICKER: id]` | Send a sticker |
| `[VOICE: url]` | Send a voice message |
| `[FILE: path]` | Send a file (shows filename) |

---

## 🇬🇧 Troubleshooting

### Webhook returns 401

The plugin auto-whitelists the webhook from auth middleware. If you still get 401:

```bash
systemctl restart qwenpaw
```

### Plugin not loading

```bash
journalctl -u qwenpaw --since "5 min ago" --no-pager | grep -i zalo
```

---

## 🇬🇧 License

MIT License

---

<a name="中文"></a>

## 🇨🇳 中文

通过 Zalo Bot Creator API 将 QwenPaw 连接到 **Zalo**。支持 Webhook 和轮询模式、自动重连、群组监控、速率限制和输入状态指示器。

> **作者:** [lamnguyen3119](https://github.com/lamnguyen3119) &nbsp;|&nbsp; **版本:** 2.3.1 &nbsp;|&nbsp; **QwenPaw:** ≥ 2.3.0

---

## 🇨🇳 功能

| 功能 | 描述 |
|------|------|
| 🔄 **Webhook 和轮询** | 支持两种消息接收模式 |
| 🔁 **自动重连** | VPS/QwenPaw 重启后自动恢复连接 |
| 👥 **群组监控** | 3 种模式：`loud`（完整）、`silent`（仅日志）、`mention_only` |
| ⚡ **速率限制** | 可配置的速率限制，防止刷屏 |
| ⌨️ **输入状态** | Bot 处理消息时显示"正在输入..." |
| 🖼️ **发送图片/贴纸** | 通过魔术令牌发送图片、贴纸和语音 |
| 🩺 **健康检查** | 定期连接健康监测 |
| 🛡️ **认证绕过** | 自动将 Webhook 从 QwenPaw 认证中间件中列入白名单 |

---

## 🇨🇳 安装

### 前提条件

- QwenPaw ≥ 2.0.0
- Python ≥ 3.10
- 已在 Bot Creator 注册的 Zalo OA 账号

### 第一步：下载插件

```bash
cd /root/.qwenpaw/plugins
git clone https://github.com/lamnguyen3119/zalo-channel-plugin.git zalo-channel
```

### 第二步：安装依赖

```bash
/root/.qwenpaw/venv/bin/pip install aiohttp fastapi
```

### 第三步：重启 QwenPaw

```bash
systemctl restart qwenpaw
```

### 第四步：从 Zalo 获取 Bot Token

1. 访问 [Zalo Bot Creator](https://bot.zapps.me/)
2. 创建新 Bot 或选择现有 Bot
3. 进入 **设置** → **Bot 信息** → 复制 **Bot Token**
4. 进入 **Webhook** → 输入你的 Webhook URL：
   ```
   https://your-domain.com/api/plugin/zalo/webhook
   ```
5. *（可选）* 生成 **Secret Token** 用于 Webhook 验证

### 第五步：在 QwenPaw 中配置

1. 打开 QwenPaw Web UI
2. 进入 **设置** → **频道** → **Zalo**
3. 填写 Bot Token 和偏好设置
4. 启用频道 → **保存**

---

## 🇨🇳 配置项

| 字段 | 类型 | 默认值 | 描述 |
|------|------|--------|------|
| `mode` | 选择 | `webhook` | 模式：`webhook` 或 `polling` |
| `bot_token` | 密码 | *（必填）* | Zalo Bot Creator 的 Bot Token |
| `secret_token` | 密码 | — | Webhook 验证密钥令牌 |
| `poll_interval` | 数字 | `30` | 轮询间隔（秒） |
| `max_retries` | 数字 | `3` | 最大重试次数 |
| `max_message_len` | 数字 | `2000` | 每条消息最大长度 |
| `show_typing` | 开关 | `true` | 显示"正在输入..." |
| `auto_reconnect` | 开关 | `true` | 失败时自动重连 |
| `health_check_interval` | 数字 | `300` | 健康检查间隔（秒） |
| `group_monitor_mode` | 选择 | `loud` | 群组模式：`loud`、`silent`、`mention_only` |
| `rate_limit_max` | 数字 | `30` | 每分钟最大消息数 |

---

## 🇨🇳 环境变量

```bash
export ZALO_BOT_TOKEN="your_bot_token_here"
export ZALO_MODE="webhook"
export ZALO_SECRET_TOKEN="your_secret_token"
```

---

## 🇨🇳 魔术令牌（发送媒体）

在回复消息中使用，用于发送图片、贴纸和语音：

| 令牌 | 功能 |
|------|------|
| `[IMAGE: url]` | 发送图片 |
| `[STICKER: id]` | 发送贴纸 |
| `[VOICE: url]` | 发送语音消息 |
| `[FILE: path]` | 发送文件（显示文件名） |

---

## 🇨🇳 故障排除

### Webhook 返回 401

插件会自动将 Webhook 从认证中间件中列入白名单。如果仍然出现 401：

```bash
systemctl restart qwenpaw
```

### 插件未加载

```bash
journalctl -u qwenpaw --since "5 min ago" --no-pager | grep -i zalo
```

---

## 🇨🇳 许可证

MIT License

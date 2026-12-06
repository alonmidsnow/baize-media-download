---
name: baize-media-download
description: 统一下载抖音和小红书视频到本地，并可选一条龙执行 Whisper 本地语音转文字、3x3 画面拆解故事板与 Obsidian 知识库吸收落盘。用户发来抖音/小红书分享文案、短链、纯链接（含无 xsec_token 裸链、modal_id、rednote.com）、纯作品 ID、博主主页或本地 MP4，要求下载、转写、拆画面或判断有用后落知识库时使用。
---

# 统一媒体下载与拆解吸收：抖音 + 小红书

一条命令通吃抖音、小红书（**分享文案、短链、纯链接、无 `xsec_token` 裸链、纯 ID 均可**）以及本地 MP4，支持 **下载 → Whisper 自动转文字 → 3x3 画面故事板 → AI 判别价值后自动吸收进 Obsidian 知识库 / 拆解画面**。

> 首次使用前，请在当前 skill 目录执行 `./setup.sh`（如需小红书备用通道和 Whisper 本地转写，可直接运行 `./setup.sh --all`，或按需单独执行 `./setup.sh --with-xhs` / `./setup.sh --with-whisper`；运行 `./setup.sh --check` 可检查环境就绪状态）。

## 一、平台能力与通道降级表（免费优先，自动兜底）

| 维度 | 抖音 | 小红书 |
|---|---|---|
| 支持链接形态 | 分享文案 / `v.douyin.com` 短链 / `/video/` & `/note/` 链接 / `modal_id=` / 纯 18–20 位 ID / 博主主页 | 分享文案 / `xhslink.com` 短链 / 带 `xsec_token` 链接 / `rednote.com` / **无 `xsec_token` 纯裸链** / **纯 24 位 hex ID** |
| 下载通道（自动降级） | ① 内置 `douyin_js`（Playwright + 系统 Chrome）→ ② `agent-browser` 抓流 + ffmpeg 合轨 → ③ 可选 TikHub 兜底（`$0.001`） | ① `yt-dlp`（Chrome 登录态可用时优先带，否则自动退无 cookie `yt-dlp`）→ ② 可选 `XHS-Downloader`（免 cookie + `ExploreData.db` 元数据）→ ③ 无 token 纯裸链或风控时可选 TikHub `app_v2` 兜底（`$0.01`，加 `--no-paid-fallback` 可禁用） |
| 默认画质 | **720p**（超过 720p 自动转码，体积约降 70%；`--quality high` 保留原片） | 最高码率档 |
| 元数据留存 | 同目录保存 `<视频名>.meta.json`（作者/标题/描述/赞藏评转） | 同目录保存 `<视频名>.meta.json` |

## 二、常用命令（统一入口 `scripts/dl.py`）

在当前 skill 目录下运行：

```bash
# 1. 纯下载（抖音/小红书分享文案、短链、纯链接、纯 ID 混传都行）
python3 scripts/dl.py "https://www.douyin.com/video/7667590381990628635"
python3 scripts/dl.py "https://www.xiaohongshu.com/explore/69e75029000000002003af0a"

# 2. 下载 + Whisper 自动语音转文字（输出 .txt + .srt + 语速/前5秒钩子 .analysis.json）
python3 scripts/dl.py "<链接>" --transcribe

# 3. 一键拉片备料：下载 + Whisper 转写 + 3x3 画面拆解故事板（最常用）
python3 scripts/dl.py "<链接>" --ingest

# 4. 下载 + 转写 + 故事板 + 直接落盘 Obsidian 收件箱（可指定目录与领域）
python3 scripts/dl.py "<链接>" --ingest --to-vault --vault-domain AI

# 5. 对已下载的本地 MP4 直接补跑转写 / 画面故事板 / 落知识库
python3 scripts/dl.py "/path/to/video.mp4" --ingest --to-vault

# 6. 只要 4 帧快查故事板 / 严禁任何付费兜底 / 只要原片画质
python3 scripts/dl.py "<链接>" --ingest --grid 4x1 --no-paid-fallback --quality high

# 7. 抖音博主主页批量（最多 20 条，需 agent-browser）或只列不下载
python3 scripts/dl.py "https://www.douyin.com/user/MS4wLj..." --limit 20
python3 scripts/dl.py "<主页链接>" --list-only
```

默认下载目录（可用 `--out` 或环境变量 `MEDIA_DOWNLOAD_OUT_DOUYIN` / `MEDIA_DOWNLOAD_OUT_XHS` 覆盖）：
- 抖音 → `~/Downloads/抖音下载/`
- 小红书 → `~/Downloads/小红书下载/`

## 三、AI 自动拆解吸收协议（下载 → Whisper → 价值判别 → 知识库 / 拆画面）

当用户发来抖音/小红书链接并希望**“下下来转写，有用的话自动吸收进知识库，或者拆解画面”**时，按下面三步执行：

1. **一键拉片备料**：运行 `python3 scripts/dl.py "<用户输入>" --ingest --json`，一次拿到本地 MP4、`.meta.json`、Whisper `.txt`/`.srt`（含实测语速与前 5s / 前 15s / 结尾 12s）、以及 `_storyboard_3x3.jpg` 画面故事板。
2. **先读转写与看故事板，做价值分流（不把低质水文塞进知识库）**：
   - **A 类｜高价值知识 / 工具 / 方法论干货**：
     - 先用 `python3 scripts/post_process.py "<video.mp4>" --to-vault --vault-domain "<主领域>"` 落盘到用户的 Obsidian 收件箱（默认 `~/Documents/Obsidian Vault/01-收件箱`，可通过 `--vault-dir` 或环境变量 `MEDIA_DOWNLOAD_VAULT_DIR` 指定）；
     - 保留「原始内容（Whisper 语音转写）」原样不动，将 AI 提炼的「已确认事实 / 核心方法与可复用步骤 / 画面节奏借鉴点 / 待核验项 / 派生方向」写入笔记底部的 `## 处理备注（AI 拆解吸收区）`。
   - **B 类｜画面 / 节奏 / 封面强对标样本**（口播不一定长，但前 5 秒、切镜、字卡、构图值得借鉴）：
     - 实际读取并查看 `_storyboard_3x3.jpg` 图像，拆解前 5 秒视觉钩子、切镜节奏、屏显字卡布局与信息密度；
     - 如用户同时要求入库，再执行落盘并把画面拆解结论写入处理备注区。
   - **C 类｜信息密度低 / 情绪水文 / 标题党**：
     - 直接给出 3 行摘要与「不入库理由」，保留本地转写即可，不污染用户的 Obsidian 知识库。
3. **默认只读不删**：落盘知识库默认不覆盖已有笔记（除非显式 `--force`），不自动删除本地已下载视频。

## 四、内部模块与依赖说明

```text
scripts/
├── dl.py              统一入口：全形态链接识别 → 多层下载 → 720p 压缩 → 串联后处理
├── post_process.py    后处理引擎：Whisper 本地转写 + 3x3/4x1 故事板 + Obsidian 落盘
├── douyin_fetch.py    抖音抓流（内置 douyin_js 优先，agent-browser 兜底，含 modal_id/多跳短链）
├── douyin_js/         抖音 Playwright 脚本 + 独立 package.json（复用系统 Chrome）
└── xhs_downloader/    可选：运行 ./setup.sh --with-xhs 拉取的第三方 XHS-Downloader（不进 git）
```

- **Whisper 模型**：默认调用 `whisper-cli` + `~/.local/share/whisper/models/ggml-large-v3-turbo-q5_0.bin`（找不到时按 `medium` → `small` 回退；也可用 `--whisper-model` 或 `WHISPER_MODEL_PATH` 指定；GPU/Metal 报错自动加 `--no-gpu` CPU 兜底）。
- **小红书纯裸链兜底**：小红书服务端对无 `xsec_token` 裸链会直接 404；当免费层受限时，`dl.py` 可从 `TIKHUB_API_KEY`（环境变量或 `~/.config/baize-media-download/keys.env`）走单次 `app_v2/get_video_note_detail`（`$0.01`）取视频直链与完整元数据；加 `--no-paid-fallback` 可彻底禁用付费请求。
- **故事板渲染**：自动探测带 Pillow 的本机 Python 绘制带中文标题与时间戳的九宫格；无 Pillow 时自动降级纯 `ffmpeg tile` 拼图。

## 五、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 小红书纯裸链走 `--no-paid-fallback` 失败 | 小红书服务端对无 `xsec_token` 链接返回 404 | 去掉 `--no-paid-fallback` 并配置 `TIKHUB_API_KEY`，或从小红书 App「分享 → 复制链接」 |
| 小红书 `No video formats` / 无视频流 | 目标为图文笔记，不是视频 | 确认作品类型 |
| 抖音「要求登录 / 安全验证」 | 网页端触发风控 | 配置 `TIKHUB_API_KEY` 自动兜底（`$0.001`），或用 `agent-browser` 手动过一次验证 |
| Whisper 提示未找到模型 | 缺少 `whisper-cli` 或 `ggml-*.bin` | 运行 `./setup.sh --with-whisper` 一键配置，或设置 `WHISPER_MODEL_PATH` |

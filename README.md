# baize-media-download

一个面向内容创作者与 AI Agent 的**抖音 + 小红书视频统一下载与拆解吸收工具**（同时提供 CLI 命令行与标准 `SKILL.md`）。

一条命令，把抖音 / 小红书的**分享文案、短链、纯链接、无 `xsec_token` 裸链、纯作品 ID、抖音博主主页或本地 MP4**，跑通整条拉片流水线：

> **多层免费优先下载 → 本地 Whisper 语音转文字（`.txt` / `.srt` + 语速与钩子分析） → 自适应 `3×3` / `4×1` 画面拆解故事板 → 标准化写入 Obsidian 知识库收件箱**

> 作者：**白泽BAIZE**　抖音 / 小红书：**白泽BAIZE**　协议：**MIT**

---

## 目录

- [一、它解决什么问题](#一它解决什么问题)
- [二、支持的输入形态](#二支持的输入形态)
- [三、下载通道与自动降级机制](#三下载通道与自动降级机制)
- [四、快速开始（安装与配置）](#四快速开始安装与配置)
- [五、两种使用方式](#五两种使用方式)
- [六、输出产物一览](#六输出产物一览)
- [七、完整参数与环境变量](#七完整参数与环境变量)
- [八、目录结构](#八目录结构)
- [九、常见问题排查](#九常见问题排查)
- [十、开源致谢、合规说明与协议](#十开源致谢合规说明与协议)

---

## 一、它解决什么问题

日常刷到高价值教程或爆款对标视频时，最耗时间的往往不是“看”，而是来回切工具：

1. **链接形态太杂**：手机复制出来的分享文案带一堆字和话题，网页端复制的小红书链接经常缺 `xsec_token` 直接 404，抖音短链又多层跳转。
2. **下载完只是躺硬盘**：没有逐字稿、没有画面关键帧，过两天完全忘了视频讲了什么，AI 也没法帮你提炼吸收。
3. **工具散落、容易踩坑**：有的脚本强绑登录态、有的遇到代理就 403/降画质、有的 Whisper 跑出满屏“请不吝点赞订阅”幻觉字幕。

`baize-media-download` 把这些环节收口进一个统一入口 `scripts/dl.py`：

- **全形态输入直贴即用**：不用手抠 URL，手机复制的整段分享文案直接丢进去就行，一次可混传多个抖音/小红书链接与本地视频。
- **免费优先，失败自动降级**：抖音与小红书各自内置 3 层通道，优先走免费本地通道；只有免费层受限（或小红书无 `xsec_token` 纯裸链）且配置了 `TIKHUB_API_KEY` 时才按次触发兜底；加 `--no-paid-fallback` 可彻底锁死纯免费模式。
- **本地离线 Whisper 转写 + 节奏分析**：基于 `whisper.cpp`（`whisper-cli`），内置中文短视频口播提示词与常见幻觉过滤，自动产出干净的 `.txt`、`.srt` 以及 `.analysis.json`（含实测语速字/分、节奏分档、前 5 秒 / 前 15 秒 / 结尾 12 秒钩子文本）。GPU/Metal 报错自动回退 CPU，不中途崩掉。
- **黄金前 5 秒加密抽帧故事板**：`3×3` 故事板自动识别横竖屏尺寸；对 12 秒以上视频，前 3 格加密锁定 `0.2s / 2.0s / 4.0s` 黄金开头，后 6 格均匀铺到结尾，并自动绘制中文标题与时间戳角标（未装 Pillow 自动降级纯 `ffmpeg tile` 拼图）。
- **Obsidian 标准化落盘（不污染原库）**：`--to-vault` 自动生成带 YAML Frontmatter、互动数据、开头收尾速览、原始转写区与「AI 处理备注区」的 Markdown 笔记；已存在时默认跳过不覆盖，绝不破坏已有笔记。
- **原生 AI Agent Skill**：仓库根目录自带标准 `SKILL.md`，放进 Claude Code / Antigravity / Codex / WorkBuddy 等支持 Agent Skills 的工具后，直接把链接发给 AI，即可按「下载拉片 → 价值 A/B/C 分流 → 高价值入库 / 强画面拆镜 / 水文跳过」四步协议自动执行。

---

## 二、支持的输入形态

不用手动清洗链接，以下格式全部可以直接传给 `scripts/dl.py`（支持一次混传多个）：

| 来源 | 支持的输入形态 | 示例 |
|---|---|---|
| **抖音单条** | App 分享整段文案 / `v.douyin.com` 短链 / `/video/` & `/note/` 链接 / `?modal_id=` / `iesdouyin.com` 分享页 / **纯 18–20 位数字 ID** | `"7.92 复制打开抖音... https://v.douyin.com/xxxx/"`<br>`"https://www.douyin.com/video/7667590381990628635"`<br>`"7667590381990628635"` |
| **抖音主页** | 博主主页链接（支持 `--limit` 限量或 `--list-only` 只列不下载） | `"https://www.douyin.com/user/MS4wLjABAAAA..."` |
| **小红书单条** | App 分享整段文案 / `xhslink.com` & `xhslink.cn` 短链 / 带 `xsec_token` 网页链接 / `rednote.com` / **无 `xsec_token` 纯裸链** / **纯 24 位 hex ID** | `"https://xhslink.com/o/xxxx"`<br>`"https://www.xiaohongshu.com/explore/69e75029000000002003af0a?xsec_token=..."`<br>`"69e75029000000002003af0a"` |
| **本地视频** | 任意本地 `.mp4` 文件路径（直接补跑 Whisper 转写、故事板或 Obsidian 落盘） | `"/path/to/video.mp4"` |

---

## 三、下载通道与自动降级机制

所有下载都遵循「**免费通道优先 → 失败自动逐层降级 → 同 ID 本地已存在直接复用（零网络零费用）**」原则：

```mermaid
flowchart LR
    In["输入：分享文案 / 短链 / 裸链 / 纯ID / 本地MP4"] --> Route{"平台自动识别"}

    Route -->|"抖音"| D1["通道1（免费）：内置 douyin_js<br/>Playwright + 系统 Chrome"]
    D1 -->|"失败 / 缺依赖"| D2["通道2（免费）：agent-browser 抓流<br/>+ ffmpeg 无损合轨"]
    D2 -->|"风控拦截且允许兜底"| D3["通道3（可选付费）：TikHub<br/>fetch_one_video ($0.001/次)"]
    D1 & D2 & D3 --> D4["默认超过720p自动压缩省空间<br/>(--quality high 保留原片)"]

    Route -->|"小红书（直连去代理）"| X1["通道1（免费）：yt-dlp<br/>Chrome Cookie 优先，失败退无 Cookie"]
    X1 -->|"失败"| X2["通道2（免费可选）：XHS-Downloader<br/>免 Cookie + ExploreData.db 元数据"]
    X2 -->|"无 xsec_token 裸链或风控"| X3["通道3（可选付费）：TikHub<br/>app_v2 ($0.01/次，免 token)"]

    Route -->|"本地 MP4"| Post
    D4 & X1 & X2 & X3 --> Post["可选后处理流水线 (--ingest / --to-vault)<br/>Whisper 转写 + 3x3/4x1 故事板 + Obsidian 落盘"]
```

### 各通道详情与费用说明

| 平台 | 优先级 | 通道 | 费用 | 依赖组件 | 说明 |
|---|---|---|---|---|---|
| **抖音** | ① | `douyin_js`（Playwright + 系统 Chrome） | 免费 | Node.js + Chrome + `./setup.sh` | 拦截 `aweme/detail` 接口直下 MP4 并校验音视频轨，同时写入完整赞藏评转元数据 |
| **抖音** | ② | `agent-browser` + `ffmpeg` | 免费 | `agent-browser`（可选） | 浏览器播放抓流并合轨；**博主主页批量下载**也依赖此组件 |
| **抖音** | ③ | TikHub `fetch_one_video` | ~$0.001/次 | `TIKHUB_API_KEY`（可选） | 仅前两层均失败且未加 `--no-paid-fallback` 时触发 |
| **小红书** | ① | `yt-dlp`（Chrome Cookie → 无 Cookie 自动降级） | 免费 | `yt-dlp` | 小红书请求自动剥离代理环境变量直连，避免代理出口触发风控或降画质 |
| **小红书** | ② | `XHS-Downloader`（本地可选） | 免费 | `./setup.sh --with-xhs` | 免 Chrome Cookie，自动读取 `ExploreData.db` 拿到完整标题、正文与赞藏评转 |
| **小红书** | ③ | TikHub `app_v2/get_video_note_detail` | ~$0.01/次 | `TIKHUB_API_KEY`（可选） | 专治**无 `xsec_token` 纯裸链 / 纯 24 位 ID**（小红书网页端对裸链直接返回 404）或免费层风控 |

> **不想产生任何付费调用？** 只要不配置 `TIKHUB_API_KEY`，或在命令后加上 `--no-paid-fallback`，就绝不会发出任何 TikHub 请求。

---

## 四、快速开始（安装与配置）

### 1. 克隆仓库

**方式 A：作为 AI Agent Skill 安装（推荐）**

直接克隆到你使用的 Agent 工具的 skills 目录：

```bash
# Claude Code
git clone https://github.com/alonmidsnow/baize-media-download.git ~/.claude/skills/baize-media-download

# Antigravity / Gemini
git clone https://github.com/alonmidsnow/baize-media-download.git ~/.gemini/config/skills/baize-media-download

# Codex
git clone https://github.com/alonmidsnow/baize-media-download.git ~/.codex/skills/baize-media-download
```

**方式 B：作为普通本地命令行工具使用**

```bash
git clone https://github.com/alonmidsnow/baize-media-download.git
cd baize-media-download
```

### 2. 安装系统基础依赖

以 macOS（Homebrew）为例：

```bash
# 必选基础：音视频处理与合并 + Node.js（抖音通道 1）+ yt-dlp（小红书通道 1）
brew install ffmpeg node yt-dlp

# 可选：启用 --transcribe / --ingest 本地离线语音转文字
brew install whisper-cpp

# 可选：让 3x3 / 4x1 故事板带中文标题与时间戳标签（不装也能自动用纯 ffmpeg 拼图）
python3 -m pip install Pillow
```

> 抖音通道 1 复用本机已安装的 **Google Chrome**，不会额外下载几百 MB 的 Chromium。

### 3. 运行一键安装与环境自检脚本

```bash
cd baize-media-download

# 基础安装：仅安装 scripts/douyin_js 的 Playwright 依赖并自检环境（仅用下载功能选这个）
./setup.sh

# 一键安装全部可选能力（推荐）：Playwright + 小红书免 Cookie 备用通道 + Whisper 本地转写模型
./setup.sh --all

# 也可以按需单独加装某一项：
./setup.sh --with-xhs                              # 加装第三方小红书备用通道 XHS-Downloader（GPL-3.0）
./setup.sh --with-whisper                          # 自动装 whisper-cpp（macOS）并下载默认 turbo 模型（~574MB）
./setup.sh --with-whisper --whisper-model small    # 指定更轻量的 small 模型（~466MB，也可选 medium）

# 随时检查本机哪些通道和后处理能力已就绪（只读不改）
./setup.sh --check
```

> **Whisper 说明**：仓库已内置完整的自动转写流水线（`scripts/post_process.py`），仅因 `whisper-cli` 二进制与约 574 MB 模型文件过大不随 Git 仓库分发。运行 `./setup.sh --with-whisper` 即可自动完成安装与断点续传下载；如果官方 HuggingFace 连接超时，脚本会自动切换国内镜像 `https://hf-mirror.com` 重试（也可直接指定 `HF_ENDPOINT=https://hf-mirror.com ./setup.sh --with-whisper`）。
>
> 若想手动下载模型，直接放到 `~/.local/share/whisper/models/`，或通过 `--whisper-model /path/to/model.bin` / 环境变量 `WHISPER_MODEL_PATH` 指定任意模型路径。

### 4. （可选）配置 TikHub 兜底 Key

只有当你需要**下载无 `xsec_token` 的小红书纯裸链 / 纯 24 位 ID**，或希望在浏览器风控时自动兜底时才需要配置：

```bash
# 方式 1：环境变量
export TIKHUB_API_KEY="your_api_key_here"

# 方式 2：持久化写入配置文件（权限仅本人可读）
mkdir -p ~/.config/baize-media-download
cat > ~/.config/baize-media-download/keys.env <<'EOF'
TIKHUB_API_KEY="your_api_key_here"
EOF
chmod 600 ~/.config/baize-media-download/keys.env
```

> 安全保证：代码绝不会把 API Key 或带签名的临时视频直链写入 `.meta.json` 或打印到终端日志。

---

## 五、两种使用方式

### 方式 A：作为 AI Agent Skill 直接发链接对话

装进 Agent 的 skills 目录后，直接在对话里贴链接就行，例如：

- **纯下载**：“帮我下载这条抖音视频：`https://v.douyin.com/xxxx/`”
- **拉片并吸收进知识库**：“把这条小红书视频下下来转成文字，看看有没有干货；有用的话提炼要点写进我 Obsidian 收件箱，水文就给个 3 行总结别入库：`https://xhslink.com/xxxx`”
- **拆解开头画面与节奏**：“拉一下这条对标视频，出 `3×3` 故事板和前 5 秒口播，帮我拆它的开头钩子和切镜节奏：`https://www.douyin.com/video/...`”
- **补处理本地视频**：“把桌面上这个 `demo.mp4` 转成文字并做一张 3×3 画面故事板”

AI 会按 `SKILL.md` 里的四步协议自动调用 `scripts/dl.py --ingest --json`，读完转写稿和故事板后再做 A / B / C 价值分流，不会把水文直接塞进你的知识库。

### 方式 B：命令行直接使用（常用示例）

```bash
# 1. 纯下载（抖音/小红书分享文案、短链、裸链、纯 ID 随便混传）
python3 scripts/dl.py "https://www.douyin.com/video/7667590381990628635"
python3 scripts/dl.py "https://www.xiaohongshu.com/explore/69e75029000000002003af0a"

# 2. 下载 + Whisper 本地语音转文字（输出 .txt + .srt + .analysis.json）
python3 scripts/dl.py "<链接>" --transcribe

# 3. 一键拉片备料（最常用）：下载 + Whisper 转写 + 3x3 画面故事板
python3 scripts/dl.py "<链接>" --ingest

# 4. 一条龙入库：下载 + 转写 + 故事板 + 写入 Obsidian 指定目录与领域
python3 scripts/dl.py "<链接>" --ingest --to-vault \
  --vault-dir "~/Documents/Obsidian Vault/01-收件箱" \
  --vault-domain "AI"

# 5. 对已下载的本地 MP4 直接补跑转写 / 故事板 / 入库
python3 scripts/dl.py "/path/to/video.mp4" --ingest --to-vault

# 6. 纯免费模式 + 4 帧快查故事板 + 保留原片画质不压缩
python3 scripts/dl.py "<链接>" --ingest --grid 4x1 --no-paid-fallback --quality high

# 7. 抖音博主主页批量下载（最多 20 条）或只列出作品链接不下载（需 agent-browser）
python3 scripts/dl.py "https://www.douyin.com/user/MS4wLj..." --limit 20
python3 scripts/dl.py "https://www.douyin.com/user/MS4wLj..." --list-only

# 8. 单独运行后处理脚本（仅对本地 MP4 做转写、出图、入库）
python3 scripts/post_process.py "/path/to/video.mp4" --transcribe --frames --to-vault --json
```

---

## 六、输出产物一览

运行 `python3 scripts/dl.py "<链接>" --ingest --to-vault` 后，默认保存到 `~/Downloads/抖音下载/` 或 `~/Downloads/小红书下载/`（可用 `--out` 修改），生成一套完整的可复用资产：

```text
~/Downloads/抖音下载/
├── 作者名-视频标题-7667590381990628635.mp4                  # 视频文件（抖音默认压缩至 720p，--quality high 留原片）
├── 作者名-视频标题-7667590381990628635.meta.json            # 作者、标题、正文、赞藏评转、来源链接、下载通道
├── 作者名-视频标题-7667590381990628635.txt                  # Whisper 过滤幻觉后的干净口播逐字稿
├── 作者名-视频标题-7667590381990628635.srt                  # 带精确时间轴的字幕文件
├── 作者名-视频标题-7667590381990628635.analysis.json        # 时长分档、语速(字/分)、前5s/前15s/结尾12s钩子汇总
└── 作者名-视频标题-7667590381990628635_storyboard_3x3.jpg   # 3x3 画面拆解故事板（前3帧锁定黄金前5秒）
```

同时会在 `--vault-dir` 生成一篇标准化 Obsidian 笔记，结构如下：

```markdown
---
来源: 抖音
作者: "作者名"
来源链接: "https://www.douyin.com/video/7667590381990628635"
收录日期: 2026-12-06
资产类型: 原始资料
领域: "AI"
状态: 原始
置信度: 低
实践状态: 未实践
摄入状态: 待处理
---

# 视频标题

## 来源说明
- 原始载体：抖音视频（时长 1:28，中短单点（1–5min），720x1280）
- 互动数据：赞 12800 / 藏 3400 / 评 420 / 转 980
- 实测语速：348 字/分（510 字，高完播紧凑口播（320–389字/分））
- 本地文件 / 画面故事板路径...

## 开头与收尾速览（Whisper 自动提取）
- **前 5 秒**：...
- **前 15 秒**：...
- **结尾 12 秒**：...

## 原始内容（Whisper 语音转写）
> 原始内容永不覆盖；AI 提炼、判断与画面拆解一律写在下方「处理备注」。
...

## 处理备注（AI 拆解吸收区）
- 已确认事实：
- 核心方法 / 可复用步骤：
- 画面与节奏借鉴点（结合故事板）：
- 待核验：
- 可能的派生方向（知识卡 / 选题 / 封面参考）：
```

---

## 七、完整参数与环境变量

### `scripts/dl.py` 命令行参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `targets` | 必填（可多个） | 抖音/小红书分享文案、短链、网页链接、纯 ID、博主主页或本地 `.mp4` 路径 |
| `--out DIR` | `~/Downloads/抖音下载` 或 `~/Downloads/小红书下载` | 指定下载输出目录 |
| `--platform` | `auto` | 强制指定平台：`auto` / `douyin` / `xiaohongshu` |
| `--quality` | `low` | 抖音画质档位：`low`（超过 720p 自动压缩省约 70% 空间）/`high`（保留原片） |
| `--limit N` | `20` | 抖音博主主页模式最多下载条数 |
| `--list-only` | 关闭 | 抖音模式仅列出作品链接，不实际下载 |
| `--no-cookies` | 关闭 | 小红书下载时不读取本机 Chrome Cookie |
| `--no-paid-fallback` | 关闭 | 严禁任何 TikHub 付费兜底，仅走免费通道 |
| `--transcribe`, `-t` | 关闭 | 下载后自动执行 Whisper 本地语音转文字 |
| `--frames`, `-f` | 关闭 | 下载后自动生成画面拆解故事板 |
| `--grid` | `3x3` | 故事板格数：`3x3`（前 5 秒加密 + 全局覆盖）或 `4x1`（4 帧快查） |
| `--ingest` | 关闭 | 快捷组合，等价 `--transcribe --frames` |
| `--to-vault` | 关闭 | 自动写入 Obsidian Markdown 笔记（未加 `-t` 时会自动补跑转写） |
| `--vault-dir DIR` | `~/Documents/Obsidian Vault/01-收件箱` | 自定义知识库落盘目录 |
| `--vault-domain TEXT` | 空 | 写入笔记 YAML Frontmatter 的领域标签（如 `AI`、`内容创作`） |
| `--whisper-model` | 自动探测 | 模型文件路径或简写：`large` / `turbo` / `medium` / `small` |
| `--language` | `zh` | Whisper 转写语言代码（如 `zh`、`en`、`ja`） |
| `--force` | 关闭 | 已存在视频/转写/故事板/笔记时强制重跑并覆盖 |
| `--json` | 关闭 | 将完整结构化结果以 JSON 输出到 `stdout`（进度日志输出到 `stderr`） |

> 提示：直接调用 `scripts/douyin_fetch.py` 还支持 `--user-of`（传入单条视频链接，自动反查并下载该作者整个主页，需 `agent-browser`）和 `--scroll N`（控制主页滚动轮数）。

### 支持的环境变量

| 环境变量 | 作用 |
|---|---|
| `TIKHUB_API_KEY`（或 `TIKHUB_API_TOKEN`） | 可选 TikHub 兜底凭证（也可放进 `~/.config/baize-media-download/keys.env`） |
| `MEDIA_DOWNLOAD_OUT_DOUYIN` | 覆盖抖音默认下载目录 |
| `MEDIA_DOWNLOAD_OUT_XHS` | 覆盖小红书默认下载目录 |
| `MEDIA_DOWNLOAD_VAULT_DIR` | 覆盖 `--to-vault` 默认 Obsidian 落盘目录 |
| `MEDIA_DOWNLOAD_VAULT_FOOTER` | 可选：追加在每篇 Obsidian 落盘笔记底部的自定义 Markdown 页脚 |
| `WHISPER_MODEL_PATH` | 指定默认 Whisper `ggml-*.bin` 模型文件路径 |
| `DOUYIN_BROWSER_PROFILE` | 指定 `douyin_js` Playwright 持久化浏览器目录（默认 `~/.local/share/baize-media-download/douyin-browser-profile`） |

---

## 八、目录结构

```text
baize-media-download/
├── README.md                          # 项目文档
├── SKILL.md                           # 标准 AI Agent Skill 指令（含四步自动吸收协议）
├── LICENSE                            # MIT License
├── setup.sh                           # 一键依赖安装与环境自检脚本
└── scripts/
    ├── dl.py                          # 统一入口：全形态链接解析 → 多层降级下载 → 720p 压缩 → 后处理编排
    ├── post_process.py                # 后处理引擎：Whisper 转写 + 语速钩子分析 + 3x3/4x1 故事板 + Obsidian 落盘
    ├── douyin_fetch.py                # 抖音下载核心（douyin_js 优先，agent-browser 兜底，含主页批量与多跳短链）
    ├── douyin_js/                     # 抖音 Playwright 抓包模块（独立 package.json，复用系统 Chrome）
    │   ├── package.json
    │   ├── package-lock.json
    │   ├── download-douyin-video.js
    │   ├── douyin-link-resolver.js
    │   └── douyin-media-download.js
    └── xhs_downloader/                # （git 忽略）运行 ./setup.sh --with-xhs 后在此拉取官方 XHS-Downloader
```

---

## 九、常见问题排查

| 现象 | 原因 | 解决方法 |
|---|---|---|
| **小红书纯裸链（无 `xsec_token`）报错失败** | 小红书服务端对不含 `xsec_token` 的网页链接直接返回 404 | ① 免费解法：从小红书 App 点击「分享 → 复制链接」（会带有效 `xsec_token`）；<br>② 裸链解法：配置 `TIKHUB_API_KEY` 且不加 `--no-paid-fallback` |
| **小红书提示 `No video formats found` / 无视频流** | 目标笔记是图文笔记（非视频），或原帖已删除 | 确认目标为视频笔记；图文笔记不在本工具下载范围内 |
| **小红书下载走本地代理反而失败或降画质** | 代理出口 IP 容易触发小红书风控 | 本工具已自动剥离小红书请求的 `*_proxy` 环境变量强制直连，一般无需手动关代理 |
| **抖音提示「要求安全验证 / 要求登录」** | 网页端触发滑块风控 | 配置 `TIKHUB_API_KEY` 自动兜底（~$0.001/次），或安装 `agent-browser` 手动过一次验证，或稍后重试 |
| **抖音提示缺少 `playwright` 依赖** | 未在 `scripts/douyin_js/` 安装 npm 依赖 | 在仓库根目录运行 `./setup.sh` |
| **Whisper 提示未找到模型或 `whisper-cli`** | 未安装 `whisper-cpp` 或缺少 `ggml-*.bin` 模型 | 直接运行 `./setup.sh --with-whisper` 一键安装并下载模型（国内网络可加 `HF_ENDPOINT=https://hf-mirror.com`） |
| **Apple Silicon / Metal 跑 Whisper 偶发报错** | 个别系统版本或 GPU 内存紧张导致 Metal 后端异常 | 已内置自动兜底：GPU 失败会自动加 `--no-gpu` 切回 CPU 重试 |
| **故事板图上没有顶部中文标题与时间戳** | 当前 Python 环境未安装 Pillow | `post_process.py` 已自动降级为纯 `ffmpeg tile` 拼图；运行 `python3 -m pip install Pillow` 即可开启带时间戳高清故事板 |
| **为什么默认是 720p？** | 拆解、转写和拉片场景下 1080p/4K 极占硬盘，720p（`crf=28`）体积约省 70% | 需要保留原片画质时，命令行加上 `--quality high` |

---

## 十、开源致谢、合规说明与协议

### 致谢

本项目整合与调用了以下优秀开源工具（均通过独立进程调用）：

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)（Unlicense）
- [Playwright](https://github.com/microsoft/playwright)（Apache-2.0）
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp)（MIT）
- [FFmpeg](https://ffmpeg.org/)
- [JoeanAmier/XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader)（GPL-3.0，本仓库不打包其源码，仅在用户主动运行 `./setup.sh --with-xhs` 时按需拉取作为可选外部命令行通道）

### 合规与使用边界

- 本项目仅供个人学习、内容研究、语音转写与合法的个人知识归档使用。
- 请遵守抖音、小红书等相关平台的服务条款，尊重原创作者的知识产权，不得用于未经授权的二次搬运、商用或大规模高频抓取。
- 网页端抓流与第三方接口可能随平台策略调整而失效，失效时工具会明确报错停止，不会静默产出损坏文件。

### 开源协议

本项目自身代码采用 [MIT License](LICENSE) 开源。欢迎提 Issue 与 PR。

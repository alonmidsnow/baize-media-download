# baize-media-download

一个面向内容创作者、效率党与 AI Agent 的**视频统一下载、本地语音转写与个人知识库沉淀工具**（同时提供 CLI 命令行与标准 `SKILL.md`）。

哪怕你是**零基础小白、电脑里还没装任何依赖软件、也没有建过 Obsidian 知识库**，也能一条命令一键配齐环境并自建可检索的个人知识库，跑通完整闭环：

> **一键自检补齐环境与知识库 → 丢视频链接自动下载（抖音 / 小红书 / B站 / YouTube / 本地 MP4） → Whisper 本地离线语音转文字 + `3×3` 画面故事板 → 自动落盘知识库 & 提炼结构化知识卡 → 自动维护多层索引 & 毫秒级找知识**

> 作者：**白泽BAIZE**　抖音 / 小红书：**白泽BAIZE**　协议：**MIT**

---

## 目录

- [一、它解决什么问题](#一它解决什么问题)
- [二、小白 3 分钟零门槛上手（含无环境自动自建）](#二小白-3-分钟零门槛上手含无环境自动自建)
- [三、支持的平台与输入形态](#三支持的平台与输入形态)
- [四、下载通道与自动降级机制](#四下载通道与自动降级机制)
- [五、自动自建知识库、索引与快速找知识](#五自动自建知识库索引与快速找知识)
- [六、两种使用方式（AI Agent 对话 / 命令行）](#六两种使用方式ai-agent-对话--命令行)
- [七、输出产物一览](#七输出产物一览)
- [八、完整参数与环境变量](#八完整参数与环境变量)
- [九、目录结构](#九目录结构)
- [十、常见问题排查](#十常见问题排查)
- [十一、开源致谢、合规说明与协议](#十一开源致谢合规说明与协议)

---

## 一、它解决什么问题

日常刷到高价值教程或爆款视频，最常见的 4 个痛点：

1. **链接太杂、下载折腾**：手机分享文案带一堆乱七八糟的字，小红书网页裸链缺 `xsec_token` 直接 404，抖音短链多层跳转。
2. **下了只吃灰，过两天全忘**：没有逐字稿、没有画面关键帧，AI 也没法帮你提炼吸收。
3. **存进文件夹就成“信息坟场”**：几十上百篇笔记堆在一起，没有索引、没有结构化知识卡，想用的时候根本找不到。
4. **小白配置环境直接劝退**：没装 `ffmpeg` / `Node` / `yt-dlp` / `Whisper` / `Chrome`，装 `pip install Pillow` 遇到 macOS/Ubuntu `externally-managed-environment` 报错，也不知道知识库目录该怎么建。

`baize-media-download` 把整条链路做成了**自包含、自动降级、自动自建**的一体化方案：

- **零基础一键自建环境**：运行 `./setup.sh --all`（Windows 运行 `python3 scripts/bootstrap.py --all`），自动补齐基础软件、在独立 `.venv` 装好 Python 依赖（彻底避开 PEP 668 报错）、没装 Chrome/Edge 自动拉取 Chromium、macOS 自动装 `whisper-cpp` + 离线模型（支持国内 `hf-mirror.com` 自动回退）、Linux/Windows 自动装跨平台 `faster-whisper`（免 C++ 编译）。
- **没有知识库就自动帮你建一套**：首次入库或初始化时，如果本机已有 Obsidian Vault 会自动识别并安全接入（绝不覆盖你原有的总索引与规则）；如果完全没有知识库，会自动在 `~/Documents/Obsidian Vault`（或你指定的任意文件夹）建好「总索引 + 收件箱 + 知识卡 + 检索索引」，**不装 Obsidian 也能直接用**。
- **每次入库自动刷新多层索引，毫秒级找知识**：支持按领域、按标签、按关键词毫秒级检索（`python3 scripts/kb.py search "关键词"`），既能让人在 Obsidian/编辑器里点表格直达，也能让 AI Agent 秒查你之前存过的所有视频干货。
- **免费优先，失败自动降级**：抖音与小红书各自内置 3 层免费优先通道，并顺带支持 B站 / YouTube；加 `--no-paid-fallback` 可彻底锁死纯免费模式。
- **本地离线转写 + 黄金前 5 秒故事板**：自动过滤 Whisper 常见幻觉字幕，统计实测语速（字/分）与前 5 秒 / 前 15 秒 / 结尾 12 秒钩子，生成带时间戳角标的 `3×3` 画面故事板。

---

## 二、小白 3 分钟零门槛上手（含无环境自动自建）

### 第 1 步：下载技能到本机

**方式 A：作为 AI Agent Skill 安装（推荐，直接在聊天窗口发链接就能用）**

```bash
# Claude Code
git clone https://github.com/alonmidsnow/baize-media-download.git ~/.claude/skills/baize-media-download

# Antigravity / Gemini
git clone https://github.com/alonmidsnow/baize-media-download.git ~/.gemini/config/skills/baize-media-download

# Codex
git clone https://github.com/alonmidsnow/baize-media-download.git ~/.codex/skills/baize-media-download
```

**方式 B：作为普通本地工具使用**

```bash
git clone https://github.com/alonmidsnow/baize-media-download.git
cd baize-media-download
```

### 第 2 步：一键自动配齐软件、模型与知识库

```bash
# macOS / Linux（一键配齐全部能力 + 自动自建知识库与索引）
./setup.sh --all

# Windows（PowerShell / 终端，跨平台 Python 引导器）
python scripts/bootstrap.py --all
```

> **它会自动帮你做什么？**
> 1. **基础软件**：macOS 有 Homebrew 时自动装缺失的 `ffmpeg` / `node` / `yt-dlp`；在 skill 内建独立 `.venv` 安装 `yt-dlp` / `Pillow`（没系统 `ffmpeg` 时还会自动补 `static-ffmpeg` 兜底）。
> 2. **抖音抓取**：安装 Playwright，有本机 Chrome 或 Edge 自动复用；都没有时自动下载 Playwright Chromium。
> 3. **本地离线转写**：macOS 自动装 `whisper-cpp` 并下载离线模型（官方源超时自动切 `https://hf-mirror.com` 镜像）；Linux / Windows / 无 Homebrew 环境自动在 `.venv` 安装跨平台 `faster-whisper`。
> 4. **小红书备用通道**：可选拉取 `XHS-Downloader` 免 Cookie 通道。
> 5. **本地知识库自建**：自动探测已有 Obsidian Vault，没有则在 `~/Documents/Obsidian Vault`（可用 `--vault-root "你的目录"` 自定义）自动创建目录与多层索引。

常用细分命令：

```bash
./setup.sh --check                                     # 只读体检：看哪些已就绪、缺什么
./setup.sh --with-whisper --whisper-model small        # 用更轻量的 small 模型
./setup.sh --init-kb --vault-root "~/Documents/我的知识库" # 自定义并记住你的知识库位置
```

### 第 3 步：丢一条链接试试完整闭环！

```bash
# 1. 下载 + 本地语音转写 + 3x3 故事板 + 自动落盘知识库 + 自动刷新索引
python3 scripts/dl.py "https://v.douyin.com/xxxx/" --ingest --to-vault --vault-domain "AI" --tags "效率,工具"

# 2. 以后随时秒搜你存过的视频知识
python3 scripts/kb.py search "关键词"
```

> 如果你是用 AI Agent（Claude Code / Antigravity / Codex / Cursor / WorkBuddy），装完 Skill 后**甚至不用记任何命令**——直接把链接发给 AI 说「帮我下载转写，有用的提炼成知识卡存进知识库」，AI 会按 `SKILL.md` 先自动体检、缺啥补啥、再帮你下载转写、提炼成卡并更新索引。

---

## 三、支持的平台与输入形态

不用手动抠链接，手机复制出来的整段分享文案直接丢进去就行（支持一次混传多个）：

| 来源 | 支持的输入形态 | 示例 |
|---|---|---|
| **抖音单条** | App 分享整段文案 / `v.douyin.com` 短链 / `/video/` & `/note/` 链接 / `?modal_id=` / `iesdouyin.com` 分享页 / **纯 18–20 位数字 ID** | `"7.92 复制打开抖音... https://v.douyin.com/xxxx/"`<br>`"7667590381990628635"` |
| **抖音主页** | 博主主页链接（支持 `--limit` 限量或 `--list-only` 只列不下载） | `"https://www.douyin.com/user/MS4wLjABAAAA..."` |
| **小红书单条** | App 分享整段文案 / `xhslink.com` & `xhslink.cn` 短链 / 带 `xsec_token` 网页链接 / `rednote.com` / **无 `xsec_token` 纯裸链** / **纯 24 位 hex ID** | `"https://xhslink.com/o/xxxx"`<br>`"69e75029000000002003af0a"` |
| **B站 / YouTube** | 标准视频链接或短链（`bilibili.com` / `b23.tv` / `youtube.com` / `youtu.be`） | `"https://www.bilibili.com/video/BV1..."`<br>`"https://youtu.be/..."` |
| **本地视频** | 任意本地 `.mp4` 文件路径（直接补跑转写、故事板、落盘与建索引） | `"/path/to/video.mp4"` |

---

## 四、下载通道与自动降级机制

所有下载都遵循「**免费通道优先 → 失败自动逐层降级 → 同 ID 本地已存在直接复用（零网络零费用）**」：

```mermaid
flowchart LR
    In["输入：分享文案 / 短链 / 裸链 / 纯ID / 本地MP4"] --> Route{"平台自动识别"}

    Route -->|"抖音"| D1["通道1（免费）：douyin_js<br/>Playwright（Chrome→Edge→Chromium）"]
    D1 -->|"失败 / 缺依赖"| D2["通道2（免费）：agent-browser 抓流<br/>+ ffmpeg 无损合轨"]
    D2 -->|"风控且允许兜底"| D3["通道3（可选付费）：TikHub<br/>fetch_one_video ($0.001/次)"]
    D1 & D2 & D3 --> D4["超过720p自动压缩省空间<br/>(--quality high 保留原片)"]

    Route -->|"小红书（自动去代理直连）"| X1["通道1（免费）：yt-dlp<br/>带token优先无Cookie防弹窗，失败试Chrome"]
    X1 -->|"失败"| X2["通道2（免费可选）：XHS-Downloader<br/>免 Cookie + ExploreData.db 元数据"]
    X2 -->|"无token纯裸链或风控"| X3["通道3（可选付费）：TikHub<br/>app_v2 ($0.01/次，免 token)"]

    Route -->|"B站 / YouTube"| G1["yt-dlp 通用下载 + 元数据"]
    Route -->|"本地 MP4"| Post

    D4 & X1 & X2 & X3 & G1 --> Post["后处理与知识沉淀 (--ingest / --to-vault)<br/>Whisper 双引擎转写 + 3x3 故事板<br/>→ 知识库落盘 → 自动建索引 & 提炼知识卡"]
```

> **不想产生任何付费调用？** 只要不配置 `TIKHUB_API_KEY`，或在命令后加上 `--no-paid-fallback`，就绝不会发出任何 TikHub 请求。

---

## 五、自动自建知识库、索引与快速找知识

这是本工具区别于普通“视频下载脚本”的核心：**不仅帮你存下来，还帮你建好目录、自动维护索引、随时 1 秒找回来。**

### 1. 小白无知识库时，自动自建的标准结构

默认创建在 `~/Documents/Obsidian Vault`（可用 `--vault-root` 或环境变量 `MEDIA_DOWNLOAD_VAULT_ROOT` 自定义，也支持无 Obsidian 纯 Markdown 使用）：

```text
你的知识库/
├── 知识库总索引.md           # 全库总入口：领域统计 + 高频标签 + 最新知识卡 + 最新视频资料（自动维护）
├── AGENTS.md                 # 轻量 AI Agent 协作规则
├── 01-收件箱/                # 视频原始语音转写与拆解笔记（原始转写永不覆盖）
│   ├── _索引.md              # 自动维护的视频原始资料清单表
│   └── 抖音-作者-标题-xxxx.md
├── 02-知识卡/                # 提炼后的结构化可复用知识卡（一句话结论 + 适用场景 + 步骤 + 关联原文）
│   ├── _索引.md              # 自动维护的「按领域速查 + 按标签速查」索引表
│   └── AI-某个可复用方法.md
└── .baize-kb-index.json      # 轻量全文检索索引（供 CLI / AI 毫秒级搜索）
```

> **已有自己的 Obsidian 知识库？完全安全！**
> - 自动检测本机 Obsidian 现有 Vault（读取 `obsidian.json`）以及已有的多领域结构（例如 `02-内容创作/知识卡/`、`03-AI/知识卡/`）。
> - **绝不覆盖**你已有的自定义 `知识库总索引.md`、`AGENTS.md` 或自定义 `_索引.md`（若检测到手工索引会自动改写独立文件 `01-收件箱/_视频资料索引.md`；托管区块通过 `<!-- BAIZE_KB_INDEX_START -->` 精确替换，你在标记外手写的内容 100% 保留）。

### 2. 知识库索引、提炼知识卡与毫秒级检索（`scripts/kb.py`）

```bash
# 1. 初始化 / 自建知识库（可指定任意目录并记住配置）
python3 scripts/kb.py init --vault-root "~/Documents/我的知识库" --save-config

# 2. 按关键词快速查找知识（自动加权：标题 > 标签/领域 > 结论/备注 > 转写全文，支持多词和中文模糊召回）
python3 scripts/kb.py search "Whisper 幻觉"
python3 scripts/kb.py search "封面 构图" --domain "内容创作" --type "知识卡"

# 3. 从高价值视频提炼一张结构化「知识卡」（自动建立 [[关联原文]] 双向链接并刷新全部索引）
python3 scripts/kb.py card \
  --title "短视频前5秒钩子设计法" \
  --domain "内容创作" \
  --summary "前3秒直接抛反常识结论或结果画面，5秒内给出观众留在直播间/视频里的理由" \
  --trigger "写口播开头或优化 2 秒跳出率时" \
  --tags "口播,开头钩子,完播率" \
  --source "抖音" \
  --source-note "01-收件箱/抖音-作者-标题-1234567890" \
  --body "1. 结果前置...\n2. 痛点具象化...\n3. 删掉一切废话开场白"

# 4. 安全更新收件箱笔记的「AI 拆解吸收区」（绝不碰原始转写正文）
python3 scripts/kb.py update-note "~/Documents/Obsidian Vault/01-收件箱/抖音-xxx.md" \
  --domain "AI" --tags "工作流,知识库" --ingest-status "已处理" \
  --notes "- 核心方法：...\n- 可复用步骤：..."

# 5. 查看知识库统计与最近收录 / 手动重建全部索引
python3 scripts/kb.py stats
python3 scripts/kb.py list --limit 15
python3 scripts/kb.py reindex
```

---

## 六、两种使用方式（AI Agent 对话 / 命令行）

### 方式 A：作为 AI Agent Skill 直接发链接对话（最推荐小白）

装进 Agent 的 skills 目录后，直接在对话里说人话就行：

- **零基础首次上手**：“把这条视频下载转写，如果有干货就整理成知识卡存进我的知识库，方便我以后查找：`https://v.douyin.com/xxxx/`”
  - AI 会先自动跑环境体检，缺软件/缺模型/缺知识库就自动补齐，再下载、转写、判断价值、落库、成卡、刷索引。
- **随时找回之前存过的知识**：“查一下我知识库里之前存过的关于 AI 提示词 / 封面构图的视频和知识卡”
  - AI 会调用 `kb.py search` 秒速定位卡片与原文链接，直接把方法和原视频地址给你。
- **拆解画面与开头节奏**：“拉一下这条对标视频，出 `3×3` 故事板和前 5 秒口播，帮我拆开头钩子和切镜：`https://xhslink.com/xxxx`”
- **补处理本地视频**：“把桌面上这个 `demo.mp4` 转成文字并存进我的知识库”

### 方式 B：命令行直接使用

```bash
# 1. 纯下载（支持分享文案、短链、裸链、纯 ID 混传）
python3 scripts/dl.py "https://www.douyin.com/video/7667590381990628635"
python3 scripts/dl.py "https://xhslink.com/o/xxxx"

# 2. 一键拉片备料：下载 + Whisper 本地转写 + 3x3 画面故事板
python3 scripts/dl.py "<链接>" --ingest

# 3. 一条龙入库并自动建索引：下载 + 转写 + 故事板 + 落盘知识库 + 刷新总索引
python3 scripts/dl.py "<链接>" --ingest --to-vault --vault-domain "AI" --tags "工具,效率"

# 4. 指定自定义知识库根目录入库
python3 scripts/dl.py "<链接>" --ingest --to-vault --vault-root "~/Documents/我的知识库"

# 5. 对已下载的本地 MP4 直接补跑转写 / 故事板 / 入库建索引
python3 scripts/dl.py "/path/to/video.mp4" --ingest --to-vault

# 6. 纯免费模式 + 4 帧快查故事板 + 保留原片画质
python3 scripts/dl.py "<链接>" --ingest --grid 4x1 --no-paid-fallback --quality high
```

---

## 七、输出产物一览

运行 `python3 scripts/dl.py "<链接>" --ingest --to-vault` 后：

1. **本地媒体与转写产物**（默认在 `~/Downloads/抖音下载/`、`~/Downloads/小红书下载/`、`~/Downloads/视频下载/`）：
   - `*.mp4`：视频文件（默认压缩至 720p 省空间，`--quality high` 留原片）
   - `*.meta.json`：作者、标题、正文、赞藏评转、原帖链接、下载通道
   - `*.txt` / `*.srt`：过滤幻觉后的干净口播逐字稿与带时间轴字幕
   - `*.analysis.json`：时长分档、语速（字/分）、前 5 秒 / 前 15 秒 / 结尾 12 秒钩子文本
   - `*_storyboard_3x3.jpg`：自适应横竖屏 `3×3` 画面故事板（前 3 格加密锁定 `0.2s / 2.0s / 4.0s` 黄金开头）
2. **知识库资产与实时索引**（默认在 `~/Documents/Obsidian Vault/`）：
   - `01-收件箱/<来源-作者-标题-ID>.md`：带标准 YAML Frontmatter、互动数据、开头收尾速览、原始转写区与 AI 拆解备注区的笔记
   - `01-收件箱/_索引.md`、`知识库总索引.md`、`.baize-kb-index.json`：同步自动更新，马上就能搜到！

---

## 八、完整参数与环境变量

### `scripts/dl.py` 常用参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `targets` | 必填（可多个） | 抖音/小红书/B站/YouTube 分享文案、短链、链接、纯 ID 或本地 `.mp4` |
| `--out DIR` | `~/Downloads/<平台>下载` | 指定下载输出目录 |
| `--platform` | `auto` | 强制指定：`auto` / `douyin` / `xiaohongshu` / `bilibili` / `youtube` |
| `--quality` | `low` | 画质档位：`low`（≤720p 省空间）/`high`（保留原片） |
| `--no-paid-fallback` | 关闭 | 严禁任何 TikHub 付费兜底，仅走纯免费通道 |
| `--transcribe`, `-t` | 关闭 | 下载后执行本地 Whisper 语音转文字 |
| `--frames`, `-f` | 关闭 | 下载后生成画面拆解故事板 |
| `--grid` | `3x3` | 故事板格数：`3x3` 或 `4x1` |
| `--ingest` | 关闭 | 快捷组合，等价 `--transcribe --frames` |
| `--to-vault` | 关闭 | 自动落盘知识库（无目录自动自建）并自动刷新索引 |
| `--vault-root DIR` | 自动探测 / `~/Documents/Obsidian Vault` | 自定义知识库根目录 |
| `--vault-dir DIR` | `<vault_root>/01-收件箱` | 自定义收件箱子目录 |
| `--vault-domain TEXT` | 空 | 主领域标签（如 `AI`、`内容创作`） |
| `--tags TEXT` | 空 | 笔记标签（逗号分隔，如 `AI,知识库,工作流`） |
| `--summary TEXT` | 自动提取 | 一句话核心结论（写入 Frontmatter 与索引表） |
| `--whisper-model` | 自动探测 | 模型路径或简写：`large` / `turbo` / `medium` / `small` |
| `--language` | `zh` | Whisper 转写语言（如 `zh`、`en`、`ja`） |
| `--force` | 关闭 | 已存在时强制重跑并覆盖 |
| `--json` | 关闭 | 输出结构化 JSON 到 `stdout` |

### 可选环境变量

| 环境变量 | 作用 |
|---|---|
| `MEDIA_DOWNLOAD_VAULT_ROOT` | 覆盖默认知识库根目录 |
| `MEDIA_DOWNLOAD_VAULT_DIR` | 覆盖默认收件箱目录 |
| `MEDIA_DOWNLOAD_VAULT_FOOTER` | 可选：追加在每篇入库笔记底部的自定义 Markdown 页脚 |
| `TIKHUB_API_KEY` | 可选末级兜底凭证（也可放进 `~/.config/baize-media-download/keys.env`） |
| `WHISPER_MODEL_PATH` | 指定自定义 `ggml-*.bin` 模型路径 |
| `HF_ENDPOINT` | 自定义 HuggingFace 镜像（默认官方失败时自动回退 `https://hf-mirror.com`） |
| `MEDIA_DOWNLOAD_OUT_DOUYIN` / `MEDIA_DOWNLOAD_OUT_XHS` | 覆盖默认视频下载目录 |
| `DOUYIN_BROWSER_PROFILE` | 自定义 Playwright 持久化浏览器目录 |

---

## 九、目录结构

```text
baize-media-download/
├── README.md                          # 项目文档
├── SKILL.md                           # 标准 AI Agent Skill 指令（含 Step 0 自检自建 + 知识库闭环）
├── LICENSE                            # MIT License
├── setup.sh                           # macOS / Linux 一键安装、自建与体检入口
└── scripts/
    ├── env_utils.py                   # 共享环境探测、PATH 自动补齐、Obsidian Vault 识别与配置管理
    ├── bootstrap.py                   # 跨平台环境自检与一键自建引擎（macOS / Linux / Windows）
    ├── kb.py                          # 知识库自建、多层索引自动维护、知识卡创建与毫秒级检索引擎
    ├── dl.py                          # 统一入口：多平台链接解析 → 降级下载 → 压缩 → 后处理编排
    ├── post_process.py                # 后处理引擎：双引擎 Whisper 转写 + 3x3/4x1 故事板 + 入库建索引
    ├── douyin_fetch.py                # 抖音下载核心（douyin_js 优先，agent-browser 兜底）
    ├── douyin_js/                     # 抖音 Playwright 模块（Chrome → Edge → Chromium 自动降级）
    └── xhs_downloader/                # （git 忽略）可选 ./setup.sh --with-xhs 拉取的 XHS-Downloader
```

---

## 十、常见问题排查

| 现象 | 原因 | 解决方法 |
|---|---|---|
| **小白第一次用，电脑啥软件和目录都没装** | 缺少基础依赖与知识库目录 | 直接运行 `./setup.sh --all`（Windows 运行 `python scripts/bootstrap.py --all`），一次自动补齐环境与知识库 |
| **没有装 Obsidian 也能用吗？** | 可以！知识库本质是标准 Markdown 文件夹 | 直接用 Finder / VS Code / Typora 打开 `知识库总索引.md`，或用 `python3 scripts/kb.py search "关键词"` / 让 AI 帮你搜；以后装了 Obsidian 直接“打开本地仓库”无缝衔接 |
| **没有装 Google Chrome 怎么办？** | `douyin_js` 需要浏览器环境 | 代码已支持自动按 `Chrome → Edge → Playwright Chromium` 降级；`./setup.sh` 检测到无 Chrome/Edge 时会自动下载 Chromium |
| **Linux / Windows 没有 `whisper-cpp` 怎么办？** | 非 macOS 环境无 Homebrew `whisper-cpp` | `bootstrap.py --with-whisper` 会自动在独立 `.venv` 中安装跨平台 `faster-whisper`，`post_process.py` 自动无缝切换，零 C++ 编译 |
| **小红书纯裸链（无 `xsec_token`）报错失败** | 小红书服务端对裸链返回 404 | ① 免费解法：从小红书 App 点击「分享 → 复制链接」（带有效 `xsec_token`）；<br>② 裸链解法：配置 `TIKHUB_API_KEY` 且不加 `--no-paid-fallback` |
| **小红书提示 `No video formats found`** | 该帖为图文笔记（非视频）或已删除 | 确认目标为视频笔记 |
| **抖音提示「要求安全验证 / 要求登录」** | 网页端触发滑块风控 | 配置 `TIKHUB_API_KEY` 自动兜底（~$0.001/次），或安装 `agent-browser` 手动过一次验证 |
| **已有自己的 Obsidian Vault，会被覆盖吗？** | 不会 | `kb.py` 检测到已有自定义 `知识库总索引.md` / `AGENTS.md` 时**绝不覆盖**，仅通过独立索引或托管注释区块安全维护 |

---

## 十一、开源致谢、合规说明与协议

### 致谢

本项目整合与调用了以下优秀开源工具（均通过独立进程调用）：

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)（Unlicense）
- [Playwright](https://github.com/microsoft/playwright)（Apache-2.0）
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp)（MIT） & [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（MIT）
- [FFmpeg](https://ffmpeg.org/)
- [JoeanAmier/XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader)（GPL-3.0，本仓库不打包其源码，仅在用户主动运行 `--with-xhs` 时按需拉取作为可选外部命令行通道）

### 合规与使用边界

- 本项目仅供个人学习、内容研究、语音转写与合法的个人知识归档使用。
- 请遵守抖音、小红书、B站、YouTube 等相关平台的服务条款，尊重原创作者的知识产权，不得用于未经授权的二次搬运、商用或大规模高频抓取。
- 网页端抓流与第三方接口可能随平台策略调整而失效，失效时工具会明确报错停止，不会静默产出损坏文件。

### 开源协议

本项目自身代码采用 [MIT License](LICENSE) 开源。欢迎提 Issue 与 PR。

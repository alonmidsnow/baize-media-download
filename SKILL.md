---
name: baize-media-download
description: 统一下载抖音、小红书（及 B站/YouTube）视频到本地，自动补齐缺失软件与知识库目录，一条龙执行 Whisper 本地语音转文字、3x3 画面拆解故事板、落盘知识库、提炼知识卡并自动建立多层索引与快速检索。用户发来视频分享文案、短链、纯链接、纯 ID、本地 MP4，或要求从知识库查找已存视频知识时使用。
---

# 统一视频下载、转写与知识库沉淀（小白开箱即用版）

一条流水线跑通 **环境自检与自动补齐 → 多平台视频下载 → Whisper 本地转写 → 3x3 画面故事板 → 知识库自动落盘与提炼知识卡 → 多层索引维护与毫秒级检索**。

> **路径约定**：下文中的 `<SKILL_DIR>` 指本 `SKILL.md` 所在的目录。执行脚本时一律使用 `<SKILL_DIR>/scripts/...` 的绝对路径，不要假设当前工作目录就是技能目录。

---

## Step 0｜环境与知识库自动预检（首次或缺失依赖时必做）

小白电脑可能**既没有装软件（ffmpeg / Node / yt-dlp / Whisper / Chrome），也没有建过 Obsidian 知识库**。首次使用或遇到依赖报错时，先跑只读体检：

```bash
python3 "<SKILL_DIR>/scripts/bootstrap.py" --check --json
```

根据返回的 `overall_ready` 与 `missing` 自动处理：

1. **软件或 Whisper 缺失**：向用户简短说明将自动补齐哪些组件，直接运行一键自建脚本：
   ```bash
   python3 "<SKILL_DIR>/scripts/bootstrap.py" --all
   ```
   - macOS（有 Homebrew）会自动安装 `ffmpeg` / `node` / `yt-dlp` / `whisper-cpp` 并下载离线模型（官方源超时自动切国内 `hf-mirror.com`）。
   - Linux / Windows / 无 Homebrew 环境会自动在 `<SKILL_DIR>/.venv` 隔离安装 `yt-dlp`、`Pillow`、`faster-whisper`（免编译、避开系统 PEP 668 限制），无 Chrome/Edge 时自动拉取 Playwright Chromium。
2. **知识库尚未初始化**（`knowledge_base.ready == false`）：
   - 如果 `detected_obsidian_vaults` 探测到用户已有 Obsidian 知识库，默认复用该库且**绝不覆盖**用户原有的 `知识库总索引.md` 与 `AGENTS.md`。
   - 如果用户没有知识库，自动在 `~/Documents/Obsidian Vault`（或用户指定的 `--vault-root`）自建标准目录与索引：`知识库总索引.md`、`01-收件箱/_索引.md`、`02-知识卡/_索引.md`、`.baize-kb-index.json`。即使没装 Obsidian 也能直接按索引使用，随时可用 Obsidian 打开。
   - 若用户指定了自己的知识库文件夹，运行：`python3 "<SKILL_DIR>/scripts/bootstrap.py" --init-kb --vault-root "<用户目录>"`（自动记住配置）。

---

## Step 1｜一键拉片备料（下载 + Whisper 转写 + 3x3 故事板）

支持 **抖音 / 小红书（含分享文案、短链、无 `xsec_token` 裸链、纯 ID）/ B站 / YouTube / 本地 MP4**：

```bash
python3 "<SKILL_DIR>/scripts/dl.py" "<用户输入>" --ingest --json
```

常用变体：
- 纯免费（严禁任何 TikHub 付费兜底）：加 `--no-paid-fallback`
- 保留原片画质：加 `--quality high`
- 4 帧快查故事板：加 `--grid 4x1`
- 一步直入收件箱并自动刷索引：加 `--to-vault --vault-domain "<领域>" --tags "<标签1,标签2>"`
- 抖音博主主页批量（需 `agent-browser`）：`python3 "<SKILL_DIR>/scripts/dl.py" "<主页链接>" --limit 20`

---

## Step 2｜AI 价值分流 → 落库 + 提炼知识卡 + 自动建索引

拿到 `.txt` 逐字稿、`.analysis.json` 与 `_storyboard_3x3.jpg` 后，先读转写再看故事板，**绝不把低质水文直接塞进知识库**：

### A 类｜高价值知识 / 工具 / 方法论干货（完整入库闭环）

1. **原始转写落盘收件箱（自动建库 + 自动更新收件箱与总索引）**：
   ```bash
   python3 "<SKILL_DIR>/scripts/post_process.py" "<video.mp4>" \
     --to-vault --vault-domain "<主领域>" --tags "<标签1,标签2>" --summary "<一句话核心结论>"
   ```
2. **写入 AI 拆解备注（永不覆盖原始转写正文）**：
   ```bash
   python3 "<SKILL_DIR>/scripts/kb.py" update-note "<生成的收件箱笔记路径>" \
     --domain "<主领域>" --tags "<标签1,标签2>" --summary "<一句话核心结论>" \
     --ingest-status "已处理" --notes "<结构化要点：已确认事实/核心步骤/画面借鉴/待核验>"
   ```
3. **提炼结构化「知识卡」（让知识可复用、好查找；如用户只要存原文可跳过）**：
   ```bash
   python3 "<SKILL_DIR>/scripts/kb.py" card \
     --title "<可复用知识卡标题>" \
     --domain "<主领域>" \
     --summary "<一句话核心结论>" \
     --trigger "<什么时候会用到这张卡>" \
     --tags "<标签1,标签2>" \
     --source "<抖音/小红书/B站/YouTube>" \
     --author "<原作者>" \
     --source-url "<原帖链接>" \
     --source-note "<收件箱笔记路径>" \
     --body "<核心方法、分步动作、适用边界与避坑>"
   ```
   > 每次落盘或生成知识卡都会**自动刷新** `01-收件箱/_索引.md`、`02-知识卡/_索引.md`、`知识库总索引.md` 与 `.baize-kb-index.json`。

### B 类｜强画面 / 节奏 / 封面参考样本
- 实际查看 `_storyboard_3x3.jpg`，拆解前 5 秒视觉钩子、切镜节奏、屏显字卡布局；如用户要求归档，同样落盘收件箱并把拆解写入处理备注。

### C 类｜信息密度低 / 情绪水文 / 标题党
- 直接给出 3 行摘要与「不入库理由」，保留本地转写文件即可，不污染知识库。

---

## Step 3｜快速检索与调用知识（随时秒找）

当用户问「我之前存过关于 XX 的视频/干货吗？」「知识库里有哪些内容？」「帮我查一下 XX 方法」时，直接用内置检索引擎（自动检测变更并刷新索引）：

```bash
# 按关键词检索（支持多词、中文模糊召回、标题/标签/摘要/正文加权排序）
python3 "<SKILL_DIR>/scripts/kb.py" search "<关键词>" --json

# 按领域或类型精准筛选
python3 "<SKILL_DIR>/scripts/kb.py" search "<关键词>" --domain "AI" --type "知识卡" --json

# 查看知识库总览与最近收录
python3 "<SKILL_DIR>/scripts/kb.py" stats --json
python3 "<SKILL_DIR>/scripts/kb.py" list --limit 15 --json
```

回答时优先引用命中的「知识卡」，同时给出对应本地文件路径、核心结论与原视频链接，方便用户一键打开。

---

## 通道降级、安全边界与常见问题

| 维度 | 说明 |
|---|---|
| 抖音通道降级 | ① 内置 `douyin_js`（Playwright 自动按 Chrome → Edge → Chromium 降级）→ ② `agent-browser` 抓流 + ffmpeg → ③ 可选 TikHub（`$0.001`） |
| 小红书通道降级 | ① `yt-dlp`（带 token 优先无 Cookie 避免弹窗，失败再试 Chrome Cookie）→ ② 可选 `XHS-Downloader` → ③ 无 token 纯裸链可选 TikHub（`$0.01`） |
| B站 / YouTube | 通过 `yt-dlp` 直接下载并接入同一套 Whisper 转写 + 故事板 + 知识库索引流水线 |
| Whisper 双引擎 | 优先 `whisper-cli`（`whisper.cpp`，Metal 异常自动切 CPU），无 `whisper-cli` 时自动无缝切至 `.venv` 内的 `faster-whisper` 或 `openai-whisper` |
| 安全底线 | 默认不覆盖已有笔记（除非 `--force`）；绝不覆盖用户既有的自定义 `知识库总索引.md` / `AGENTS.md`；不自动删除本地视频；绝不泄露 `TIKHUB_API_KEY` |

| 常见现象 | 处理方式 |
|---|---|
| 首次运行缺软件 / 缺目录 / 缺 Whisper | 运行 `python3 "<SKILL_DIR>/scripts/bootstrap.py" --all`（或 `./setup.sh --all`）一键补齐 |
| 小红书纯裸链（无 `xsec_token`）失败 | 从 App「分享 → 复制链接」（免费带 token），或配置 `TIKHUB_API_KEY` 走兜底 |
| 小红书提示 `No video formats` | 该帖为图文笔记，非视频 |
| 抖音提示「要求登录 / 安全验证」 | 配置 `TIKHUB_API_KEY` 自动兜底，或用 `agent-browser` 手动过一次验证 |

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations
"""
跨平台环境自检与一键自建引导工具（macOS / Linux / Windows，零外部依赖）。

专门解决小白电脑「缺目录、缺软件、缺模型、缺知识库」的冷启动问题：
1. --check [--json]      只读体检：检查下载通道、Whisper 转写引擎、故事板 Pillow、浏览器与知识库状态
2. 默认安装 / --all       自动补齐系统基础软件（macOS Homebrew）、独立 Python .venv（yt-dlp/Pillow，避开 PEP 668）、
                         Playwright（有 Chrome/Edge 自动复用，无浏览器自动装 Chromium）、
                         Whisper 本地转写（macOS 用 whisper-cpp + 模型镜像兜底；Linux/Windows 自动装 faster-whisper）、
                         并自动自建本地知识库与索引！
3. --init-kb             仅自建/刷新知识库目录与索引（绝不覆盖用户已有的 Obsidian 总索引）

示例：
    python3 scripts/bootstrap.py --check
    python3 scripts/bootstrap.py --check --json
    python3 scripts/bootstrap.py --all
    python3 scripts/bootstrap.py --all --vault-root "~/Documents/我的视频知识库"
    python3 scripts/bootstrap.py --init-kb --vault-root "~/Documents/我的视频知识库"
"""

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import urllib.request

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import env_utils  # noqa: E402
import kb  # noqa: E402

SKILL_ROOT = env_utils.SKILL_ROOT
JS_DIR = SCRIPTS_DIR / "douyin_js"
XHS_DIR = SCRIPTS_DIR / "xhs_downloader" / "XHS-Downloader"
TSINGHUA_PYPI = "https://pypi.tuna.tsinghua.edu.cn/simple"

WHISPER_MODEL_MAP = {
    "large": "ggml-large-v3-turbo-q5_0.bin",
    "turbo": "ggml-large-v3-turbo-q5_0.bin",
    "medium": "ggml-medium.bin",
    "small": "ggml-small.bin",
}


def log(msg: str):
    print(msg, file=sys.stderr)


def ok_msg(msg: str):
    log(f"  ✅ {msg}")


def warn_msg(msg: str):
    log(f"  ⚠️  {msg}")


def miss_msg(msg: str):
    log(f"  ❌ {msg}")


def run_cmd(cmd: list[str], cwd: Path | None = None, env: dict | None = None, timeout: int = 900) -> subprocess.CompletedProcess:
    full_env = env_utils.enrich_path(dict(os.environ if env is None else env))
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=full_env, text=True, timeout=timeout)


def check_environment(vault_root: str | None = None) -> dict:
    """全面只读体检：覆盖软件、浏览器、转写引擎、模型与知识库索引。"""
    env_utils.enrich_path()
    os_name = platform.system()

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    ffmpeg_bin = env_utils.find_bin("ffmpeg")
    ffprobe_bin = env_utils.find_bin("ffprobe")
    node_bin = env_utils.find_bin("node")
    npm_bin = env_utils.find_bin("npm")
    git_bin = env_utils.find_bin("git")
    ytdlp_bin = env_utils.find_bin("yt-dlp")
    ab_bin = env_utils.find_bin("agent-browser")
    brew_bin = env_utils.find_bin("brew") if env_utils.is_macos() else None

    pw_installed = (JS_DIR / "node_modules" / "playwright").is_dir()
    browser_info = env_utils.find_browser()

    xhs_py = env_utils.get_venv_python(XHS_DIR / ".venv")
    xhs_ready = (XHS_DIR / "main.py").is_file() and (xhs_py is not None)

    whisper_cli = env_utils.find_whisper_cli()
    whisper_model = env_utils.find_whisper_model()
    faster_whisper_py = env_utils.find_python_with_module("faster_whisper")
    openai_whisper_cli = env_utils.find_bin("whisper")

    whisper_engine = None
    if whisper_cli and whisper_model:
        whisper_engine = "whisper-cli"
    elif faster_whisper_py:
        whisper_engine = "faster-whisper"
    elif openai_whisper_cli:
        whisper_engine = "openai-whisper"

    pil_py = env_utils.find_python_with_module("PIL")
    has_tikhub = bool(env_utils.load_tikhub_key())

    # 知识库状态
    resolved_root, resolved_inbox = env_utils.resolve_vault_paths(vault_root)
    obsidian_vaults = env_utils.detect_existing_obsidian_vaults()
    kb_exists = resolved_root.is_dir() and resolved_inbox.is_dir()
    kb_layout = kb.detect_vault_layout(resolved_root, resolved_inbox) if resolved_root.is_dir() else None
    json_idx = resolved_root / kb.JSON_INDEX_NAME
    kb_indexed = json_idx.is_file()
    kb_counts = {}
    if kb_indexed:
        try:
            kb_counts = json.loads(json_idx.read_text(encoding="utf-8")).get("counts") or {}
        except Exception:
            kb_counts = {}

    ready_douyin = bool(ffmpeg_bin and ffprobe_bin and ((node_bin and pw_installed and browser_info["found"]) or ab_bin or has_tikhub))
    ready_xhs = bool(ytdlp_bin or xhs_ready or has_tikhub)
    ready_transcribe = bool(ffmpeg_bin and whisper_engine)
    ready_kb = bool(kb_exists and kb_indexed)

    missing = []
    if not (ffmpeg_bin and ffprobe_bin):
        missing.append("ffmpeg/ffprobe")
    if not node_bin:
        missing.append("node")
    if not pw_installed:
        missing.append("douyin_js(playwright)")
    if not browser_info["found"]:
        missing.append("browser(Chrome/Edge/Chromium)")
    if not ytdlp_bin:
        missing.append("yt-dlp")
    if not whisper_engine:
        missing.append("whisper(本地转写引擎/模型)")
    if not ready_kb:
        missing.append("knowledge_base(知识库目录与索引)")

    recommended_cmd = (
        f'python3 "{SCRIPTS_DIR / "bootstrap.py"}" --all'
        if missing
        else ""
    )

    return {
        "os": os_name,
        "skill_root": str(SKILL_ROOT),
        "python": {"version": py_ver, "executable": sys.executable, "venv": str(env_utils.get_venv_python() or "")},
        "core": {
            "ffmpeg": ffmpeg_bin,
            "ffprobe": ffprobe_bin,
            "git": git_bin,
            "brew": brew_bin,
        },
        "douyin": {
            "ready": ready_douyin,
            "node": node_bin,
            "npm": npm_bin,
            "playwright_installed": pw_installed,
            "browser": browser_info,
            "agent_browser": ab_bin,
        },
        "xiaohongshu": {
            "ready": ready_xhs,
            "yt_dlp": ytdlp_bin,
            "xhs_downloader": xhs_ready,
        },
        "post_process": {
            "transcribe_ready": ready_transcribe,
            "active_whisper_engine": whisper_engine,
            "whisper_cli": whisper_cli,
            "whisper_model": str(whisper_model) if whisper_model else None,
            "faster_whisper_python": faster_whisper_py,
            "openai_whisper_cli": openai_whisper_cli,
            "pillow_python": pil_py,
            "tikhub_configured": has_tikhub,
        },
        "knowledge_base": {
            "ready": ready_kb,
            "vault_root": str(resolved_root),
            "inbox_dir": str(resolved_inbox),
            "exists": kb_exists,
            "indexed": kb_indexed,
            "layout": kb_layout["layout"] if kb_layout else "not_initialized",
            "counts": kb_counts,
            "detected_obsidian_vaults": [v["path"] for v in obsidian_vaults],
        },
        "overall_ready": bool(ready_douyin and ready_xhs and ready_transcribe and ready_kb),
        "missing": missing,
        "recommended_command": recommended_cmd,
    }


def print_check_report(rep: dict):
    log("")
    log(f"==> 环境与知识库自检（baize-media-download | {rep['os']}）")

    log("\n[1. 基础软件]")
    ok_msg(f"python3: {rep['python']['version']}" + (f"（已建 skill .venv）" if rep["python"]["venv"] else ""))
    if rep["core"]["ffmpeg"] and rep["core"]["ffprobe"]:
        ok_msg(f"ffmpeg & ffprobe: {rep['core']['ffmpeg']}")
    else:
        miss_msg("缺少 ffmpeg / ffprobe（音视频处理与抽帧必选）")
    if rep["core"]["git"]:
        ok_msg(f"git: {rep['core']['git']}")
    else:
        warn_msg("缺少 git（仅可选 XHS-Downloader 需要）")

    log("\n[2. 抖音下载通道]")
    dy = rep["douyin"]
    if dy["node"]:
        ok_msg(f"node: {dy['node']}")
    else:
        miss_msg("缺少 Node.js（抖音免费通道 1 需要）")
    if dy["playwright_installed"]:
        ok_msg("douyin_js playwright: 已安装")
    else:
        warn_msg("douyin_js playwright 未安装")
    if dy["browser"]["found"]:
        ok_msg(f"浏览器可用: {dy['browser']['channel']} ({dy['browser']['path']})")
    else:
        miss_msg("未检测到 Chrome / Edge / Playwright Chromium（抖音抓取需要浏览器）")
    if dy["agent_browser"]:
        ok_msg("agent-browser: 已安装（抖音通道 2 & 主页批量可用）")

    log("\n[3. 小红书 / B站 / YouTube 下载通道]")
    xhs = rep["xiaohongshu"]
    if xhs["yt_dlp"]:
        ok_msg(f"yt-dlp: {xhs['yt_dlp']}")
    else:
        miss_msg("缺少 yt-dlp（小红书通道 1 / B站 / YouTube 需要）")
    if xhs["xhs_downloader"]:
        ok_msg("XHS-Downloader: 已安装（小红书免 Cookie 备用通道 2 可用）")
    else:
        warn_msg("未安装 XHS-Downloader（可选：加 --with-xhs 安装）")

    log("\n[4. 本地 Whisper 语音转写 & 故事板]")
    pp = rep["post_process"]
    if pp["active_whisper_engine"] == "whisper-cli":
        ok_msg(f"本地转写就绪（whisper.cpp）：{pp['whisper_model']}")
    elif pp["active_whisper_engine"] == "faster-whisper":
        ok_msg(f"本地转写就绪（faster-whisper）：{pp['faster_whisper_python']}")
    elif pp["active_whisper_engine"] == "openai-whisper":
        ok_msg(f"本地转写就绪（openai-whisper）：{pp['openai_whisper_cli']}")
    else:
        miss_msg("本地 Whisper 尚未就绪（运行 bootstrap.py --with-whisper 或 ./setup.sh --all 一键安装）")
    if pp["pillow_python"]:
        ok_msg("Pillow (PIL): 已就绪（故事板带中文标题与时间戳角标）")
    else:
        warn_msg("未检测到 Pillow（仍可降级纯 ffmpeg 拼图；运行 bootstrap.py 会自动装进 .venv）")
    if pp["tikhub_configured"]:
        ok_msg("TIKHUB_API_KEY: 已配置（可选末级兜底可用）")
    else:
        warn_msg("未配置 TIKHUB_API_KEY（纯免费通道不受影响；仅小红书无 token 裸链需要）")

    log("\n[5. 本地知识库与自动索引]")
    kb_i = rep["knowledge_base"]
    if kb_i["ready"]:
        c = kb_i.get("counts") or {}
        ok_msg(
            f"知识库就绪: {kb_i['vault_root']}（模式: {kb_i['layout']}，"
            f"知识卡 {c.get('cards', 0)} 张 / 收件箱 {c.get('inbox', 0)} 篇 / 总计 {c.get('total', 0)} 篇）"
        )
    elif kb_i["exists"]:
        warn_msg(f"知识库目录已存在但尚未建立索引: {kb_i['vault_root']}（运行 kb.py reindex 即可补建）")
    else:
        miss_msg(f"知识库尚未创建: {kb_i['vault_root']}（运行 bootstrap.py --init-kb 自动自建）")
    if kb_i["detected_obsidian_vaults"]:
        log(f"     检测到本机 Obsidian Vault：{', '.join(kb_i['detected_obsidian_vaults'])}")

    log("")
    if rep["overall_ready"]:
        ok_msg("全部核心能力已就绪！现在可以直接发视频链接下载、转写、入库并秒搜知识。")
    else:
        warn_msg("尚有未就绪项：" + ", ".join(rep["missing"]))
        log(f"  👉 一键自动补齐命令：{rep['recommended_command']}")


# ---------------- 自动安装与自建逻辑 ----------------

def ensure_skill_venv() -> Path | None:
    """在 skill 内部建立独立 Python .venv，彻底避免 macOS/Ubuntu PEP 668 pip 报错。"""
    vpy = env_utils.get_venv_python(env_utils.SKILL_VENV_DIR)
    if vpy:
        return vpy
    log(f"==> [Python 环境] 创建隔离虚拟环境 {env_utils.SKILL_VENV_DIR}")
    uv_bin = env_utils.find_bin("uv")
    try:
        if uv_bin:
            r = run_cmd([uv_bin, "venv", str(env_utils.SKILL_VENV_DIR)], timeout=120)
            if r.returncode == 0:
                vpy = env_utils.get_venv_python(env_utils.SKILL_VENV_DIR)
                if vpy:
                    ok_msg(f"已通过 uv 创建虚拟环境: {vpy}")
                    return vpy
        r = run_cmd([sys.executable, "-m", "venv", str(env_utils.SKILL_VENV_DIR)], timeout=180)
        if r.returncode == 0:
            vpy = env_utils.get_venv_python(env_utils.SKILL_VENV_DIR)
            if vpy:
                ok_msg(f"已创建虚拟环境: {vpy}")
                return vpy
    except Exception as e:
        warn_msg(f"创建 .venv 失败: {e}")
    return None


def pip_install_in_venv(vpy: Path, packages: list[str]) -> bool:
    """优先 uv pip / 默认 PyPI，国内网络受限时自动切换清华镜像重试。"""
    if not packages:
        return True
    uv_bin = env_utils.find_bin("uv")
    if uv_bin:
        cmd = [uv_bin, "pip", "install", "--python", str(vpy), *packages]
        if run_cmd(cmd, timeout=600).returncode == 0:
            return True
        warn_msg("默认源安装失败，切换清华 PyPI 镜像重试 …")
        if run_cmd(cmd + ["-i", TSINGHUA_PYPI], timeout=600).returncode == 0:
            return True
        return False

    base = [str(vpy), "-m", "pip", "install", "--upgrade", *packages]
    if run_cmd(base, timeout=600).returncode == 0:
        return True
    warn_msg("默认 PyPI 安装失败，切换清华镜像重试 …")
    return run_cmd(base + ["-i", TSINGHUA_PYPI], timeout=600).returncode == 0


def install_system_deps(skip_system: bool = False):
    log("==> [1/5] 检查并补齐基础软件（ffmpeg / node / yt-dlp / Pillow）")
    env_utils.enrich_path()
    brew = env_utils.find_bin("brew") if env_utils.is_macos() else None

    missing_brew = []
    if not (env_utils.find_bin("ffmpeg") and env_utils.find_bin("ffprobe")):
        missing_brew.append("ffmpeg")
    if not env_utils.find_bin("node"):
        missing_brew.append("node")
    if not env_utils.find_bin("yt-dlp"):
        missing_brew.append("yt-dlp")

    if missing_brew and not skip_system:
        if brew:
            log(f"  -> 检测到 Homebrew，自动安装缺失软件: {' '.join(missing_brew)}")
            r = run_cmd([brew, "install", *missing_brew], timeout=900)
            if r.returncode == 0:
                ok_msg(f"Homebrew 安装完成: {', '.join(missing_brew)}")
            else:
                warn_msg("Homebrew 安装部分失败，下面尝试使用本地 .venv 兜底 Python 工具")
        elif env_utils.is_macos():
            warn_msg("未检测到 Homebrew，无法自动安装系统级 node/ffmpeg。")
            log('     如需一键安装 Homebrew，可在终端运行：/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')
        elif env_utils.is_windows():
            winget = env_utils.find_bin("winget")
            if winget:
                log("  -> 检测到 winget，可自动安装缺失的 ffmpeg / Node.js：")
                for pkg_name, pkg_id in [("ffmpeg", "Gyan.FFmpeg"), ("node", "OpenJS.NodeJS.LTS")]:
                    if pkg_name in missing_brew:
                        log(f"     正在安装 {pkg_id} …")
                        run_cmd([winget, "install", "--id", pkg_id, "-e", "--accept-source-agreements", "--accept-package-agreements"], timeout=600)
            else:
                warn_msg("Windows 未检测到 winget，请手动安装 ffmpeg 与 Node.js (>=18)")
        else:
            warn_msg(f"Linux 环境缺少系统包 {', '.join(missing_brew)}，可执行例如: sudo apt-get update && sudo apt-get install -y ffmpeg nodejs npm")

    env_utils.enrich_path()

    # 使用 skill 独立 .venv 补齐 yt-dlp / Pillow / （如果系统依然缺 ffmpeg 则兜底 static-ffmpeg）
    venv_pkgs = []
    if not env_utils.find_bin("yt-dlp"):
        venv_pkgs.append("yt-dlp")
    if not env_utils.find_python_with_module("PIL"):
        venv_pkgs.append("Pillow")
    if not (env_utils.find_bin("ffmpeg") and env_utils.find_bin("ffprobe")):
        venv_pkgs.append("static-ffmpeg")

    if venv_pkgs:
        vpy = ensure_skill_venv()
        if vpy:
            log(f"  -> 在 skill 独立虚拟环境中安装: {', '.join(venv_pkgs)}")
            if pip_install_in_venv(vpy, venv_pkgs):
                if "static-ffmpeg" in venv_pkgs:
                    # 触发 static-ffmpeg 首次初始化二进制
                    run_cmd([str(vpy), "-c", "import static_ffmpeg; static_ffmpeg.add_paths()"], timeout=300)
                ok_msg(f".venv 依赖安装完成: {', '.join(venv_pkgs)}")
            else:
                warn_msg(f".venv 安装 {', '.join(venv_pkgs)} 未全部成功，请检查网络连接")
    else:
        ok_msg("yt-dlp / Pillow / ffmpeg 均已就绪")


def install_douyin_js():
    log("==> [2/5] 安装抖音抓取模块 (scripts/douyin_js)")
    env_utils.enrich_path()
    npm = env_utils.find_bin("npm")
    npx = env_utils.find_bin("npx")
    if not npm:
        warn_msg("未检测到 Node.js / npm，跳过 douyin_js 安装（安装 Node.js >= 18 后再运行一次即可）")
        return False

    browser = env_utils.find_browser()
    npm_env = env_utils.enrich_path(dict(os.environ))
    npm_env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"
    r = run_cmd([npm, "install", "--no-audit", "--no-fund"], cwd=JS_DIR, env=npm_env, timeout=300)
    if r.returncode != 0:
        warn_msg("npm 官方源安装失败，切换 npmmirror 国内镜像重试 …")
        r = run_cmd(
            [npm, "install", "--no-audit", "--no-fund", "--registry=https://registry.npmmirror.com"],
            cwd=JS_DIR, env=npm_env, timeout=300,
        )
    if r.returncode != 0:
        miss_msg("douyin_js Playwright 安装失败")
        return False

    if browser["found"]:
        ok_msg(f"douyin_js 就绪（自动复用本机浏览器: {browser['channel']}，免下载几百 MB Chromium）")
        return True

    # 小白电脑没装 Chrome 也没装 Edge：自动安装 Playwright Chromium 兜底！
    warn_msg("本机未检测到 Chrome / Edge，正在自动下载 Playwright Chromium 供抖音抓取使用 …")
    if npx:
        r_br = run_cmd([npx, "playwright", "install", "chromium"], cwd=JS_DIR, timeout=600)
        if r_br.returncode == 0:
            ok_msg("Playwright Chromium 自动安装完成")
            return True
    warn_msg("未能自动安装 Chromium，请安装 Google Chrome 或在 scripts/douyin_js/ 下手动运行 npx playwright install chromium")
    return False


def download_file_with_mirror(rel_path: str, target: Path) -> bool:
    """支持断点续传与 hf-mirror 自动回退的模型下载器（curl 优先，urllib 兜底）。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_size > 10 * 1024 * 1024:
        ok_msg(f"模型已存在，跳过下载: {target}")
        return True

    part = Path(str(target) + ".part")
    primary = (os.environ.get("HF_ENDPOINT") or "https://huggingface.co").rstrip("/")
    bases = [primary]
    if not os.environ.get("HF_ENDPOINT"):
        bases.append("https://hf-mirror.com")

    curl_bin = env_utils.find_bin("curl")
    for idx, base in enumerate(bases):
        url = f"{base}/{rel_path}"
        if idx > 0:
            warn_msg(f"主源连接失败，自动切换国内镜像重试: {base}")
        log(f"  -> 正在下载模型到 {target} …")
        if curl_bin:
            r = run_cmd(
                [curl_bin, "-fL", "--progress-bar", "--connect-timeout", "15", "--retry", "3", "-C", "-", "-o", str(part), url],
                timeout=1800,
            )
            if r.returncode == 0 and part.is_file() and part.stat().st_size > 10 * 1024 * 1024:
                os.replace(part, target)
                ok_msg(f"Whisper 模型下载完成: {target}")
                return True
        else:
            try:
                urllib.request.urlretrieve(url, str(part))
                if part.is_file() and part.stat().st_size > 10 * 1024 * 1024:
                    os.replace(part, target)
                    ok_msg(f"Whisper 模型下载完成: {target}")
                    return True
            except Exception as e:
                warn_msg(f"下载失败 ({base}): {e}")
    miss_msg(f"模型下载失败（临时文件保留在 {part}，重试支持断点续传；国内网络可设 HF_ENDPOINT=https://hf-mirror.com）")
    return False


def install_whisper(model_choice: str = "large", skip_system: bool = False):
    log("==> [3/5] 配置本地离线 Whisper 语音转写引擎")
    env_utils.enrich_path()
    whisper_cli = env_utils.find_whisper_cli()

    if not whisper_cli and env_utils.is_macos() and not skip_system:
        brew = env_utils.find_bin("brew")
        if brew:
            log("  -> 正在通过 Homebrew 安装 whisper-cpp …")
            r = run_cmd([brew, "install", "whisper-cpp"], timeout=600)
            if r.returncode == 0:
                env_utils.enrich_path()
                whisper_cli = env_utils.find_whisper_cli()
                ok_msg("whisper-cpp 安装完成")

    if whisper_cli:
        model_file = WHISPER_MODEL_MAP.get(model_choice.lower(), WHISPER_MODEL_MAP["large"])
        target = env_utils.DEFAULT_WHISPER_MODELS_DIR / model_file
        return download_file_with_mirror(f"ggerganov/whisper.cpp/resolve/main/{model_file}", target)

    # 非 macOS 或未装 Homebrew：自动在 skill .venv 中安装 faster-whisper（零 C++ 编译，跨平台即装即用！）
    log("  -> 当前环境无 whisper-cli，自动在 skill 独立 .venv 中安装跨平台 faster-whisper …")
    if env_utils.find_python_with_module("faster_whisper"):
        ok_msg("faster-whisper 已安装，首次转写时将自动拉取离线模型（支持 HF_ENDPOINT 镜像）")
        return True
    vpy = ensure_skill_venv()
    if vpy and pip_install_in_venv(vpy, ["faster-whisper"]):
        ok_msg("faster-whisper 安装完成！转写会自动生效（零编译，跨平台支持）")
        return True
    warn_msg("Whisper 自动安装未成功，可手动安装 whisper-cpp 或 pip install faster-whisper")
    return False


def install_xhs_downloader():
    log("==> [4/5] 安装第三方小红书免 Cookie 备用通道 XHS-Downloader (GPL-3.0)")
    git = env_utils.find_bin("git")
    if not git:
        warn_msg("未检测到 git，跳过 XHS-Downloader（小红书通道 1 yt-dlp 仍可正常使用）")
        return False
    XHS_DIR.parent.mkdir(parents=True, exist_ok=True)
    if not (XHS_DIR / "main.py").is_file():
        r = run_cmd([git, "clone", "--depth", "1", "https://github.com/JoeanAmier/XHS-Downloader.git", str(XHS_DIR)], timeout=180)
        if r.returncode != 0:
            warn_msg("拉取 XHS-Downloader 失败（网络问题），可稍后重试")
            return False
    else:
        ok_msg(f"已存在 {XHS_DIR}，跳过 clone")

    uv = env_utils.find_bin("uv")
    if uv:
        r = run_cmd([uv, "sync", "--frozen", "--no-dev"], cwd=XHS_DIR, timeout=300)
        if r.returncode == 0:
            ok_msg("XHS-Downloader 虚拟环境已通过 uv 初始化完成")
            return True

    vpy = env_utils.get_venv_python(XHS_DIR / ".venv")
    if not vpy:
        run_cmd([sys.executable, "-m", "venv", str(XHS_DIR / ".venv")], timeout=180)
        vpy = env_utils.get_venv_python(XHS_DIR / ".venv")
    if vpy:
        req = XHS_DIR / "requirements.txt"
        if req.is_file():
            r = run_cmd([str(vpy), "-m", "pip", "install", "-r", str(req)], timeout=600)
            if r.returncode != 0:
                r = run_cmd([str(vpy), "-m", "pip", "install", "-i", TSINGHUA_PYPI, "-r", str(req)], timeout=600)
            if r.returncode == 0:
                ok_msg("XHS-Downloader 虚拟环境初始化完成")
                return True
    warn_msg("XHS-Downloader 虚拟环境初始化未完成，但不影响 yt-dlp 主通道")
    return False


def init_knowledge_base(vault_root: str | None = None):
    log("==> [5/5] 初始化本地知识库目录与自动索引")
    res = kb.ensure_vault_initialized(vault_root, save_to_config=bool(vault_root))
    cnt = res["index"]["counts"]
    ok_msg(f"知识库目录已就绪: {res['vault_root']}（模式: {res['layout']}）")
    if res["created"]:
        log(f"     自动新建目录/文件: {', '.join(res['created'])}")
    ok_msg(f"索引已就绪: 知识卡 {cnt['cards']} 张 · 原始资料 {cnt['inbox']} 篇 · 总计 {cnt['total']} 篇")
    return res


def main():
    ap = argparse.ArgumentParser(description="baize-media-download 跨平台自检与一键自建脚本")
    ap.add_argument("--check", action="store_true", help="仅只读检查本机环境与知识库状态")
    ap.add_argument("--all", action="store_true", help="一键配齐：基础软件 + douyin_js + XHS-Downloader + Whisper + 知识库")
    ap.add_argument("--with-whisper", action="store_true", help="同时安装 Whisper 本地语音转写与模型")
    ap.add_argument("--whisper-model", choices=["large", "turbo", "medium", "small"], default="large", help="Whisper 模型档位（默认 large）")
    ap.add_argument("--with-xhs", action="store_true", help="同时安装可选小红书备用通道 XHS-Downloader")
    ap.add_argument("--init-kb", action="store_true", help="仅自建/初始化知识库目录与索引（不装软件）")
    ap.add_argument("--no-kb", action="store_true", help="跳过知识库自动初始化")
    ap.add_argument("--vault-root", default=None, help="自定义知识库根目录（默认自动探测或 ~/Documents/Obsidian Vault）")
    ap.add_argument("--skip-system-install", action="store_true", help="跳过 brew/winget 等系统包管理器调用")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出体检/初始化结果")
    args = ap.parse_args()

    if args.check:
        rep = check_environment(args.vault_root)
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            print_check_report(rep)
        return

    if args.init_kb and not (args.all or args.with_whisper or args.with_xhs):
        res = init_knowledge_base(args.vault_root)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    with_whisper = args.with_whisper or args.all
    with_xhs = args.with_xhs or args.all

    install_system_deps(skip_system=args.skip_system_install)
    install_douyin_js()
    if with_whisper:
        install_whisper(model_choice=args.whisper_model, skip_system=args.skip_system_install)
    else:
        log("==> [跳过] Whisper 本地转写（需要 --transcribe / --ingest 时可运行 --with-whisper 或 --all）")
    if with_xhs:
        install_xhs_downloader()
    else:
        log("==> [跳过] 可选 XHS-Downloader（需要小红书备用通道时可运行 --with-xhs 或 --all）")
    if not args.no_kb:
        init_knowledge_base(args.vault_root)

    rep = check_environment(args.vault_root)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print_check_report(rep)


if __name__ == "__main__":
    main()

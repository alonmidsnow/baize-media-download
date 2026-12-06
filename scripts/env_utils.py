#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations
"""
共享环境探测、PATH 补全与用户配置模块（零第三方依赖，跨 macOS / Linux / Windows）。

解决小白和 GUI AI Agent 常见的 4 个环境坑：
1. GUI 启动的子进程 PATH 往往缺少 /opt/homebrew/bin、/usr/local/bin、~/.local/bin 或本 skill 的 .venv/bin
2. 记住用户自定义知识库根目录（~/.config/baize-media-download/config.json）
3. 自动探测本机已有的 Obsidian Vault，或安全回退到默认目录 ~/Documents/Obsidian Vault
4. 跨平台识别系统浏览器（Chrome / Edge / Chromium）与 Python 虚拟环境路径
"""

import json
import os
from pathlib import Path
import platform
import shutil
import sys

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_ROOT / "scripts"
SKILL_VENV_DIR = SKILL_ROOT / ".venv"
CONFIG_DIR = Path.home() / ".config" / "baize-media-download"
CONFIG_FILE = CONFIG_DIR / "config.json"
DEFAULT_VAULT_ROOT = Path.home() / "Documents" / "Obsidian Vault"
DEFAULT_WHISPER_MODELS_DIR = Path(
    os.environ.get("WHISPER_MODELS_DIR")
    or (Path.home() / ".local" / "share" / "whisper" / "models")
).expanduser()


def is_windows() -> bool:
    return platform.system().lower().startswith("win")


def is_macos() -> bool:
    return platform.system() == "Darwin"


def venv_bin_dir(venv_dir: Path = SKILL_VENV_DIR) -> Path:
    return venv_dir / ("Scripts" if is_windows() else "bin")


def get_venv_python(venv_dir: Path = SKILL_VENV_DIR) -> Path | None:
    exe = venv_bin_dir(venv_dir) / ("python.exe" if is_windows() else "python")
    if exe.is_file():
        return exe
    exe3 = venv_bin_dir(venv_dir) / "python3"
    if exe3.is_file():
        return exe3
    return None


def extra_bin_dirs() -> list[str]:
    dirs = [
        str(venv_bin_dir(SKILL_VENV_DIR)),
        str(Path.home() / ".local" / "bin"),
    ]
    if is_macos():
        dirs += [
            "/opt/homebrew/bin",
            "/opt/homebrew/sbin",
            "/usr/local/bin",
        ]
    elif not is_windows():
        dirs += [
            "/usr/local/bin",
            "/usr/bin",
        ]
    else:
        local_app = os.environ.get("LOCALAPPDATA") or ""
        if local_app:
            dirs.append(os.path.join(local_app, "Microsoft", "WinGet", "Links"))
    # 如果 .venv 里装了 static-ffmpeg，也把其内置二进制目录加入候选
    vpy = get_venv_python(SKILL_VENV_DIR)
    if vpy:
        site_candidates = list(SKILL_VENV_DIR.glob("lib/python*/site-packages/static_ffmpeg/bin/*"))
        if is_windows():
            site_candidates += list(SKILL_VENV_DIR.glob("Lib/site-packages/static_ffmpeg/bin/*"))
        for sc in site_candidates:
            if sc.is_dir():
                dirs.append(str(sc))
    return [d for d in dirs if d and os.path.isdir(d)]


def enrich_path(env: dict | None = None) -> dict:
    """将常见二进制目录和本 skill .venv 前置到 PATH（幂等去重）。"""
    target_env = os.environ if env is None else env
    cur = target_env.get("PATH") or ""
    parts = [p for p in cur.split(os.pathsep) if p]
    seen = set(parts)
    prepend = []
    for d in extra_bin_dirs():
        if d not in seen:
            prepend.append(d)
            seen.add(d)
    if prepend:
        target_env["PATH"] = os.pathsep.join(prepend + parts)
    return dict(target_env)


def find_bin(name: str, extra_candidates: list[str] | None = None) -> str | None:
    """在补全后的 PATH 和常见位置查找可执行文件。"""
    enrich_path()
    found = shutil.which(name)
    if found:
        return found
    for d in extra_bin_dirs():
        cand = Path(d) / (f"{name}.exe" if is_windows() and not name.endswith(".exe") else name)
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    for c in extra_candidates or []:
        p = Path(c).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def find_browser() -> dict:
    """探测系统已安装的 Chrome / Edge / Chromium 或 Playwright 内置 Chromium。"""
    if is_macos():
        mac_apps = [
            ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("msedge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ("chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]
        for channel, p in mac_apps:
            if os.path.isfile(p):
                return {"found": True, "channel": channel, "path": p}
    elif is_windows():
        pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        la = os.environ.get("LOCALAPPDATA", "")
        win_apps = [
            ("chrome", os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe")),
            ("chrome", os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe")),
            ("chrome", os.path.join(la, "Google", "Chrome", "Application", "chrome.exe")),
            ("msedge", os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe")),
            ("msedge", os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe")),
        ]
        for channel, p in win_apps:
            if p and os.path.isfile(p):
                return {"found": True, "channel": channel, "path": p}
    else:
        for channel, bin_name in [
            ("chrome", "google-chrome"),
            ("chrome", "google-chrome-stable"),
            ("msedge", "microsoft-edge"),
            ("chromium", "chromium"),
            ("chromium", "chromium-browser"),
        ]:
            p = find_bin(bin_name)
            if p:
                return {"found": True, "channel": channel, "path": p}

    # 检查 Playwright 缓存目录里是否已下载 bundled chromium
    pw_cache_roots = [
        Path.home() / "Library" / "Caches" / "ms-playwright",
        Path.home() / ".cache" / "ms-playwright",
        Path(os.environ.get("LOCALAPPDATA") or "") / "ms-playwright" if os.environ.get("LOCALAPPDATA") else None,
    ]
    for root in pw_cache_roots:
        if root and root.is_dir():
            for child in root.iterdir():
                if child.is_dir() and child.name.startswith("chromium"):
                    return {"found": True, "channel": "playwright-chromium", "path": str(child)}

    return {"found": False, "channel": None, "path": None}


def load_config() -> dict:
    if CONFIG_FILE.is_file():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def save_config(patch: dict) -> Path:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    for k, v in patch.items():
        if v is None:
            cfg.pop(k, None)
        else:
            cfg[k] = v
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return CONFIG_FILE


def detect_existing_obsidian_vaults() -> list[dict]:
    """读取本机 Obsidian 桌面端配置文件，发现用户已存在的知识库目录（只读）。"""
    candidates = []
    if is_macos():
        candidates.append(Path.home() / "Library" / "Application Support" / "obsidian" / "obsidian.json")
    elif is_windows():
        appdata = os.environ.get("APPDATA") or ""
        if appdata:
            candidates.append(Path(appdata) / "obsidian" / "obsidian.json")
    else:
        candidates.append(Path.home() / ".config" / "obsidian" / "obsidian.json")
        candidates.append(Path.home() / ".var" / "app" / "md.obsidian.Obsidian" / "config" / "obsidian" / "obsidian.json")

    vaults = []
    seen = set()
    for cfg_path in candidates:
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        raw_vaults = data.get("vaults") or {}
        if not isinstance(raw_vaults, dict):
            continue
        for _vid, info in raw_vaults.items():
            if not isinstance(info, dict):
                continue
            vp = info.get("path")
            if not vp:
                continue
            p = Path(vp).expanduser()
            if p.is_dir():
                rp = str(p.resolve())
                if rp not in seen:
                    seen.add(rp)
                    vaults.append({
                        "path": rp,
                        "open": bool(info.get("open")),
                        "ts": info.get("ts") or 0,
                    })
    vaults.sort(key=lambda x: (1 if x["open"] else 0, x["ts"]), reverse=True)
    return vaults


def infer_vault_root_from_inbox(inbox_dir: Path) -> Path:
    """给定收件箱目录推断知识库根目录（例如 .../Obsidian Vault/01-收件箱 -> .../Obsidian Vault）。"""
    p = Path(inbox_dir).expanduser().resolve()
    inbox_names = {"01-收件箱", "收件箱", "inbox", "Inbox", "00-Inbox", "01-Inbox"}
    if p.name in inbox_names:
        return p.parent
    # 若父目录已经有 知识库总索引.md 或 .obsidian 或 AGENTS.md，也视为父目录是根目录
    parent = p.parent
    if any((parent / marker).exists() for marker in (".obsidian", "知识库总索引.md", "AGENTS.md", ".baize-kb-index.json")):
        return parent
    return p


def resolve_vault_paths(
    explicit_vault_root: str | Path | None = None,
    explicit_vault_dir: str | Path | None = None,
) -> tuple[Path, Path]:
    """
    统一解析 (vault_root, inbox_dir)。
    优先级：
      1. 命令行显式 --vault-root / --vault-dir
      2. 环境变量 MEDIA_DOWNLOAD_VAULT_ROOT / MEDIA_DOWNLOAD_VAULT_DIR
      3. 用户配置文件 ~/.config/baize-media-download/config.json
      4. 已存在的 ~/Documents/Obsidian Vault
      5. 本机 Obsidian 应用最近打开的 Vault
      6. 默认新建路径 ~/Documents/Obsidian Vault（收件箱：01-收件箱）
    """
    cfg = load_config()
    inbox_name = cfg.get("inbox_subdir") or "01-收件箱"

    if explicit_vault_root:
        root = Path(explicit_vault_root).expanduser().resolve()
        inbox = Path(explicit_vault_dir).expanduser().resolve() if explicit_vault_dir else (root / inbox_name)
        return root, inbox

    if explicit_vault_dir:
        inbox = Path(explicit_vault_dir).expanduser().resolve()
        root = infer_vault_root_from_inbox(inbox)
        return root, inbox

    env_root = (os.environ.get("MEDIA_DOWNLOAD_VAULT_ROOT") or "").strip()
    env_dir = (os.environ.get("MEDIA_DOWNLOAD_VAULT_DIR") or "").strip()
    if env_root:
        root = Path(env_root).expanduser().resolve()
        inbox = Path(env_dir).expanduser().resolve() if env_dir else (root / inbox_name)
        return root, inbox
    if env_dir:
        inbox = Path(env_dir).expanduser().resolve()
        root = infer_vault_root_from_inbox(inbox)
        return root, inbox

    cfg_root = (cfg.get("vault_root") or "").strip()
    if cfg_root:
        root = Path(cfg_root).expanduser().resolve()
        return root, root / inbox_name

    if DEFAULT_VAULT_ROOT.is_dir():
        root = DEFAULT_VAULT_ROOT.resolve()
        return root, root / inbox_name

    obsidian_vaults = detect_existing_obsidian_vaults()
    if obsidian_vaults:
        root = Path(obsidian_vaults[0]["path"]).resolve()
        return root, root / inbox_name

    root = DEFAULT_VAULT_ROOT.resolve()
    return root, root / inbox_name


def load_tikhub_key() -> str:
    """从标准环境变量或用户配置路径读取 TikHub Key（绝不打印或写入元数据文件）。"""
    for env_name in ("TIKHUB_API_KEY", "TIKHUB_API_TOKEN"):
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val
    import re
    for keys_env in (
        CONFIG_DIR / "keys.env",
        Path.home() / ".config" / "media-download" / "keys.env",
        Path.home() / ".config" / "creator" / "keys.env",
    ):
        if keys_env.is_file():
            for line in keys_env.read_text(encoding="utf-8", errors="ignore").splitlines():
                m = re.match(r"^\s*(?:export\s+)?TIKHUB_API_KEY\s*=\s*(.+?)\s*$", line)
                if m:
                    return m.group(1).strip().strip('"').strip("'")
    return ""


def find_whisper_cli() -> str | None:
    return find_bin("whisper-cli")


def find_whisper_model(explicit: str | None = None) -> Path | None:
    models_dir = DEFAULT_WHISPER_MODELS_DIR
    short_map = {
        "large": "ggml-large-v3-turbo-q5_0.bin",
        "turbo": "ggml-large-v3-turbo-q5_0.bin",
        "medium": "ggml-medium.bin",
        "small": "ggml-small.bin",
    }
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return p
        if explicit.lower() in short_map:
            cand = models_dir / short_map[explicit.lower()]
            if cand.is_file():
                return cand
    env_model = (os.environ.get("WHISPER_MODEL_PATH") or "").strip()
    candidates = []
    if env_model:
        candidates.append(Path(env_model).expanduser())
    candidates += [
        models_dir / "ggml-large-v3-turbo-q5_0.bin",
        models_dir / "ggml-medium.bin",
        models_dir / "ggml-small.bin",
    ]
    for cand in candidates:
        if cand.is_file() and cand.stat().st_size > 10 * 1024 * 1024:
            return cand
    return None


def find_python_with_module(module_name: str) -> str | None:
    """查找安装了指定 Python 模块（如 PIL / faster_whisper）的解释器，优先 skill .venv。"""
    import subprocess
    seen = set()
    vpy = get_venv_python(SKILL_VENV_DIR)
    candidates = [
        str(vpy) if vpy else None,
        sys.executable,
        find_bin("python3"),
        find_bin("python"),
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        "/usr/bin/python3",
    ]
    for cand in candidates:
        if not cand or cand in seen or not os.path.isfile(cand):
            continue
        seen.add(cand)
        try:
            chk = subprocess.run([cand, "-c", f"import {module_name}"], capture_output=True, timeout=15)
            if chk.returncode == 0:
                return cand
        except Exception:
            continue
    return None

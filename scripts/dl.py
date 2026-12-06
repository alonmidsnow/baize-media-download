#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations
"""
统一媒体下载与拆解吸收入口：抖音 + 小红书（分享文案 / 短链 / 纯链接 / 纯ID / 本地MP4 全兼容）。

用法:
    dl.py <链接或分享文案或纯ID或本地mp4> [更多目标...]
    dl.py "<链接>" --transcribe                    # 下载 + Whisper 语音转文字
    dl.py "<链接>" --frames                        # 下载 + 3x3 画面拆解故事板
    dl.py "<链接>" --ingest                        # 一键：下载 + Whisper 转写 + 3x3 故事板
    dl.py "<链接>" --ingest --to-vault             # 一键：下载 + 转写 + 故事板 + 落盘 Obsidian 01-收件箱
    dl.py "<博主主页>" --limit 20                  # 抖音主页批量
    dl.py "<链接>" --no-paid-fallback              # 严禁任何付费兜底（纯免费通道）

下载通道设计（全部自包含于本 skill，免费优先，自动降级）:
  - 抖音:
      1) 内置 douyin_js（Playwright + 系统 Chrome）
      2) agent-browser 播放抓流 + ffmpeg 合轨
      3) 可选 TikHub 兜底（$0.001/次，仅前两层均失败时触发）
      下载后默认转 720p 省空间（--quality high 保留原片）
  - 小红书（分享文案 / xhslink 短链 / 带 token 链 / rednote.com / 无 token 纯裸链 / 纯 24 位 ID）:
      1) yt-dlp（Chrome 登录态可用时优先带，不可用或失败自动降级无 cookie yt-dlp）
      2) 可选本地 XHS-Downloader（位于 scripts/xhs_downloader/XHS-Downloader，通过 ./setup.sh --with-xhs 按需安装，免 Chrome cookie + 提取 ExploreData.db 元数据）
      3) 无 xsec_token 纯裸链 / 纯 ID 或免费层被拦截时：自动走 TikHub app_v2/get_video_note_detail（$0.01/次，无需 xsec_token）直下高清流 + 元数据
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(SKILL_ROOT, "scripts")
DY_SCRIPT = os.path.join(SCRIPTS_DIR, "douyin_fetch.py")
XHS_DL_REPO = os.path.join(SCRIPTS_DIR, "xhs_downloader", "XHS-Downloader")

if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
import env_utils  # noqa: E402
import post_process as pp  # noqa: E402

env_utils.enrich_path()
_xhs_py = env_utils.get_venv_python(Path(XHS_DL_REPO) / ".venv")
XHS_DL_PY = str(_xhs_py) if _xhs_py else os.path.join(XHS_DL_REPO, ".venv", "bin", "python")

DEFAULT_OUT = {
    "douyin": os.path.expanduser(os.environ.get("MEDIA_DOWNLOAD_OUT_DOUYIN") or os.path.join(HOME, "Downloads", "抖音下载")),
    "xiaohongshu": os.path.expanduser(os.environ.get("MEDIA_DOWNLOAD_OUT_XHS") or os.path.join(HOME, "Downloads", "小红书下载")),
    "bilibili": os.path.expanduser(os.environ.get("MEDIA_DOWNLOAD_OUT_BILIBILI") or os.path.join(HOME, "Downloads", "视频下载")),
    "youtube": os.path.expanduser(os.environ.get("MEDIA_DOWNLOAD_OUT_YOUTUBE") or os.path.join(HOME, "Downloads", "视频下载")),
}

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)

XSEC_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-+/=]{16,}$")
URL_RE = re.compile(r"https?://[^\s\u3000<>，。！？、；：\"'（）【】「」『』]+")
XHS_ID_RE = re.compile(r"^[0-9a-fA-F]{24}$")
DY_ID_RE = re.compile(r"^\d{18,20}$")


def strip_proxy_env():
    """小红书相关请求必须直连：本机代理出口易被风控或降画质。"""
    return {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}


def die(msg):
    print(f"✗ {msg}", file=sys.stderr)
    sys.exit(1)


def write_sidecar_meta(video_path: str, meta: dict):
    try:
        meta_path = os.path.splitext(video_path)[0] + ".meta.json"
        # 绝不落盘带签名的视频直链或 API Key
        safe = {k: v for k, v in meta.items() if k not in ("media_url", "api_key")}
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(safe, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def load_tikhub_key() -> str:
    """从标准环境变量或用户配置路径读取 TikHub Key（绝不打印或写入元数据文件）。"""
    return env_utils.load_tikhub_key()


def tikhub_get(path: str, params: dict, api_key: str, timeout: int = 35) -> dict:
    qs = urllib.parse.urlencode(params)
    url = f"https://api.tikhub.io{path}?{qs}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": BROWSER_UA,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def validate_mp4(path: str) -> bool:
    if not os.path.isfile(path) or os.path.getsize(path) < 4096:
        return False
    ffprobe = env_utils.find_bin("ffprobe")
    if not ffprobe:
        return os.path.getsize(path) > 32768
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "stream=codec_type",
             "-show_entries", "format=duration", "-of", "json", path],
            capture_output=True, text=True, timeout=25,
        )
        if r.returncode != 0:
            return False
        d = json.loads(r.stdout or "{}")
        has_v = any(s.get("codec_type") == "video" for s in d.get("streams", []))
        dur = float((d.get("format") or {}).get("duration") or 0)
        return has_v and dur > 0
    except Exception:
        return False


# ---------------- 输入解析（分享文案 / 短链 / 纯链接 / 纯 ID / 本地 MP4） ----------------

def clean_url_tail(u: str) -> str:
    return u.rstrip(").,;】）」』\"'>")


def extract_targets(texts):
    """从分享文案 / 纯链接 / 纯ID / 本地视频路径里抽出规范化目标列表。"""
    out = []
    for raw in texts:
        raw = (raw or "").strip()
        if not raw:
            continue
        expanded_path = os.path.expanduser(raw)
        if os.path.isfile(expanded_path):
            out.append(os.path.abspath(expanded_path))
            continue
        urls = [clean_url_tail(u) for u in URL_RE.findall(raw)]
        if urls:
            out.extend(urls)
            continue
        if DY_ID_RE.fullmatch(raw) or XHS_ID_RE.fullmatch(raw):
            out.append(raw)
            continue
        # 分享文案里不含完整 http 但含路径片段
        m_dy = (
            re.search(r"[?&]modal_id=(\d{18,20})", raw)
            or re.search(r"/(?:video|note)/(\d{18,20})", raw)
        )
        if m_dy:
            out.append(m_dy.group(1))
            continue
        m_xhs = re.search(r"/(?:explore|discovery/item|note)/([0-9a-fA-F]{24})", raw)
        if m_xhs:
            out.append(m_xhs.group(1).lower())
            continue
        out.append(raw)
    return out


def detect_platform(target):
    if os.path.isfile(target):
        return "local"
    t = target.lower()
    if any(d in t for d in ("douyin.com", "iesdouyin.com")):
        return "douyin"
    if any(d in t for d in ("xiaohongshu.com", "xhslink.com", "xhslink.cn", "rednote.com")):
        return "xiaohongshu"
    if any(d in t for d in ("bilibili.com", "b23.tv")):
        return "bilibili"
    if any(d in t for d in ("youtube.com", "youtu.be")):
        return "youtube"
    if DY_ID_RE.fullmatch(t):
        return "douyin"
    if XHS_ID_RE.fullmatch(t):
        return "xiaohongshu"
    return "unknown"


# ---------------- 小红书：四层自适应下载（免费优先 + 纯裸链兜底） ----------------

def expand_xhs_short(url: str) -> str:
    """展开 xhslink 短链，并兼容纯 24 位 ID 与 rednote.com 域名。"""
    if XHS_ID_RE.fullmatch(url):
        return f"https://www.xiaohongshu.com/explore/{url.lower()}"
    if not any(d in url.lower() for d in ("xhslink.com", "xhslink.cn")):
        return url
    curl_bin = env_utils.find_bin("curl")
    if curl_bin:
        try:
            r = subprocess.run(
                [curl_bin, "-sIL", "--noproxy", "*", "--max-time", "20",
                 "-A", MOBILE_UA, "-o", os.devnull, "-w", "%{url_effective}", url],
                capture_output=True, text=True, env=strip_proxy_env(), timeout=35,
            )
            real = (r.stdout or "").strip()
            if real and real != url:
                return real
        except Exception:
            pass
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers={"User-Agent": MOBILE_UA})
        with opener.open(req, timeout=20) as resp:
            real = resp.geturl()
            if real and real != url:
                return real
    except Exception:
        pass
    return url


def parse_xhs_url(url: str):
    """返回 (note_id, has_valid_token)。"""
    m = re.search(r"/(?:explore|discovery/item|note)/([0-9a-fA-F]{24})", url)
    note_id = m.group(1).lower() if m else ""
    if not note_id and XHS_ID_RE.fullmatch(url):
        note_id = url.lower()
    qs = url.split("?", 1)[1] if "?" in url else ""
    token = ""
    for kv in qs.split("&"):
        if kv.startswith("xsec_token="):
            token = urllib.parse.unquote(kv.split("=", 1)[1])
            break
    has_token = bool(token and XSEC_TOKEN_RE.match(token))
    return note_id, has_token


def find_ytdlp():
    return env_utils.find_bin("yt-dlp")


def chrome_cookies_spec():
    """检测本机可访问的 Chrome Cookie 配置（返回 'chrome' / 'chrome:Profile 1' / None）。"""
    bases = [
        Path.home() / "Library" / "Application Support" / "Google" / "Chrome",
        Path.home() / ".config" / "google-chrome",
        Path.home() / "AppData" / "Local" / "Google" / "Chrome" / "User Data",
    ]
    for base in bases:
        if (base / "Default" / "Cookies").is_file() or (base / "Default" / "Network" / "Cookies").is_file():
            return "chrome"
        if (base / "Profile 1" / "Cookies").is_file() or (base / "Profile 1" / "Network" / "Cookies").is_file():
            return "chrome:Profile 1"
    return None


def clean_title(text, limit=40):
    t = re.sub(r"#[^#\[\]]*(?:\[话题\])?#", " ", text or "")
    t = re.sub(r"\[话题\]", " ", t)
    t = re.sub(r"[\r\n\t]+", " ", t)
    t = re.sub(r"[/\\:*?\"<>|]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit].strip()


def xhs_ytdlp_try(ytdlp: str, url: str, note_id: str, out_dir: str, force: bool, chrome_spec=None):
    """单次 yt-dlp 尝试（可带或可不带 Chrome cookies）。返回 (item_dict | None, err_msg)。"""
    cookie_args = ["--cookies-from-browser", chrome_spec] if chrome_spec else []
    meta_cmd = [ytdlp, "--proxy", "", "--no-warnings", "--no-playlist", "--ignore-no-formats-error", "-J"] + cookie_args + [url]
    r_meta = subprocess.run(meta_cmd, capture_output=True, text=True, env=strip_proxy_env(), timeout=90)
    meta = {}
    if r_meta.returncode == 0 and r_meta.stdout.strip():
        try:
            meta = json.loads(r_meta.stdout)
        except ValueError:
            meta = {}
    else:
        tail = (r_meta.stderr or r_meta.stdout).strip().splitlines()
        return None, (tail[-1][:200] if tail else "yt-dlp 取元数据失败")

    formats = [f for f in (meta.get("formats") or []) if f.get("vcodec") not in (None, "none")]
    if not formats:
        return None, "No video formats found"

    best = max(formats, key=lambda f: f.get("filesize") or f.get("filesize_approx") or 0)
    fmt_id = best.get("id")
    raw_title = (meta.get("title") or "").strip()
    raw_desc = (meta.get("description") or "").strip()
    # yt-dlp 有时把 title 返回成笔记标题，有时返回垃圾值，优先用有意义的 title 或清洗后的 desc
    display_title = clean_title(raw_title if (raw_title and not raw_title.startswith("小红书")) else raw_desc)
    fname = f"{display_title}-{note_id}.mp4" if display_title else f"{note_id}.mp4"
    target = os.path.join(out_dir, fname)

    if os.path.exists(target) and not force:
        item_meta = {
            "platform": "xiaohongshu",
            "id": note_id,
            "source_url": url,
            "author": meta.get("uploader") or "",
            "title": raw_title or display_title,
            "desc": raw_desc,
            "download_channel": "yt-dlp(cached)",
        }
        write_sidecar_meta(target, item_meta)
        return {**item_meta, "note_id": note_id, "path": target, "skipped": True}, ""

    cmd = [ytdlp, "--proxy", "", "--no-warnings", "--no-playlist", "--no-part", "-S", "br"] + cookie_args
    if force:
        cmd += ["--force-overwrites"]
    if fmt_id:
        cmd += ["-f", str(fmt_id)]
    cmd += ["-o", target, url]

    r = subprocess.run(cmd, capture_output=True, text=True, env=strip_proxy_env(), timeout=600)
    if r.returncode == 0 and validate_mp4(target):
        item_meta = {
            "platform": "xiaohongshu",
            "id": note_id,
            "source_url": url,
            "author": meta.get("uploader") or "",
            "title": raw_title or display_title,
            "desc": raw_desc,
            "download_channel": "yt-dlp(chrome)" if chrome_spec else "yt-dlp(nocookie)",
        }
        write_sidecar_meta(target, item_meta)
        return {**item_meta, "note_id": note_id, "path": target}, ""

    tail = (r.stderr or r.stdout).strip().splitlines()
    return None, (tail[-1][:200] if tail else "yt-dlp 下载失败")


def xhs_bundled_downloader_try(url: str, note_id: str, out_dir: str, force: bool):
    """通道 2：可选本地 XHS-Downloader（位于 scripts/xhs_downloader/XHS-Downloader），免 Chrome cookie 且提取 ExploreData.db。"""
    main_py = os.path.join(XHS_DL_REPO, "main.py")
    if not os.path.isfile(main_py):
        return None, "未安装可选 XHS-Downloader（可运行 ./setup.sh --with-xhs 安装）"
    if os.path.isfile(XHS_DL_PY):
        runner = [XHS_DL_PY, main_py]
    elif shutil.which("uv"):
        runner = ["uv", "run", "--frozen", "--no-dev", "--directory", XHS_DL_REPO, "python", "main.py"]
    else:
        return None, "内置 XHS-Downloader 缺少虚拟环境"

    with tempfile.TemporaryDirectory(prefix="md_xhsdl_") as td:
        cmd = runner + [
            "--url", url,
            "--work_path", td,
            "--folder_name", "notes",
            "--record_data", "true",
            "--download_record", "false",
            "--video_preference", "bitrate",
            "--max_retry", "2",
            "--timeout", "20",
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, env=strip_proxy_env(), timeout=180)
        except subprocess.TimeoutExpired:
            return None, "XHS-Downloader 超时"

        work = Path(td)
        videos = [p for p in work.rglob("*.mp4") if p.stat().st_size > 4096]
        if not videos:
            return None, f"XHS-Downloader 未取得视频（exit={r.returncode}）"

        # 提取 ExploreData.db 元数据
        db_meta = {}
        for db in work.rglob("ExploreData.db"):
            try:
                with sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True) as con:
                    con.row_factory = sqlite3.Row
                    row = con.execute("SELECT * FROM explore_data LIMIT 1").fetchone()
                    if row:
                        db_meta = dict(row)
            except sqlite3.Error:
                pass

        real_id = str(db_meta.get("作品ID") or note_id or "").lower()
        author = str(db_meta.get("作者昵称") or "")
        raw_title = str(db_meta.get("作品标题") or "")
        raw_desc = str(db_meta.get("作品描述") or "")
        title_clean = clean_title(raw_title or raw_desc)
        fname = f"{title_clean}-{real_id}.mp4" if (title_clean and real_id) else (f"{real_id}.mp4" if real_id else videos[0].name)
        target = os.path.join(out_dir, fname)

        src = max(videos, key=lambda p: p.stat().st_size)
        if not validate_mp4(str(src)):
            return None, "XHS-Downloader 下载文件未通过 ffprobe 校验"
        if not os.path.exists(target) or force:
            shutil.copy2(src, target)

        def parse_cn_count(v):
            if v is None:
                return None
            s = str(v).replace(",", "").replace("+", "").strip()
            if not s:
                return None
            m = re.fullmatch(r"([0-9.]+)\s*([万wW千kK])", s)
            if m:
                mult = 10000 if m.group(2) in ("万", "w", "W") else 1000
                return int(round(float(m.group(1)) * mult))
            try:
                return int(float(s))
            except ValueError:
                return s

        item_meta = {
            "platform": "xiaohongshu",
            "id": real_id,
            "source_url": url,
            "author": author,
            "title": raw_title or title_clean,
            "desc": raw_desc,
            "metrics": {
                "likes": parse_cn_count(db_meta.get("点赞数量")),
                "saves": parse_cn_count(db_meta.get("收藏数量")),
                "comments": parse_cn_count(db_meta.get("评论数量")),
                "shares": parse_cn_count(db_meta.get("分享数量")),
            },
            "download_channel": "xhs-downloader",
        }
        write_sidecar_meta(target, item_meta)
        return {**item_meta, "note_id": real_id, "path": target}, ""


def xhs_tikhub_fallback(note_id: str, orig_url: str, out_dir: str, force: bool):
    """通道 3：针对无 xsec_token 的纯裸链 / 纯 24 位 ID，走 TikHub app_v2（$0.01/次，无需 xsec_token）。"""
    api_key = load_tikhub_key()
    if not api_key:
        return None, "未配置 TIKHUB_API_KEY（无法对无 xsec_token 裸链走付费兜底）"
    if not note_id:
        return None, "无法提取 24 位小红书 note_id"

    raw = None
    last_err = ""
    for attempt in range(2):
        try:
            raw = tikhub_get("/api/v1/xiaohongshu/app_v2/get_video_note_detail", {"note_id": note_id}, api_key)
            break
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="ignore")
            try:
                det = (json.loads(body).get("detail") or {})
                msg = det.get("message_zh") or det.get("message") or body[:160]
            except Exception:
                msg = body[:160]
            last_err = f"TikHub 上游返回 HTTP {e.code}（通常不扣费）：{msg[:120]}"
        except Exception as e:
            last_err = f"TikHub 请求失败：{e}"
    if raw is None:
        return None, last_err

    # 提取匹配卡片
    card = None
    dd = (raw.get("data") or {}).get("data")
    candidates = []
    if isinstance(dd, list):
        candidates = dd
    elif isinstance(dd, dict):
        candidates = [dd]
    for it in candidates:
        if not isinstance(it, dict):
            continue
        if str(it.get("id") or it.get("note_id") or "").lower() == note_id:
            card = it
            break
        for sub in it.get("note_list") or []:
            if isinstance(sub, dict) and str(sub.get("id") or sub.get("note_id") or "").lower() == note_id:
                card = sub
                break
        if card:
            break
    if not card and candidates and isinstance(candidates[0], dict):
        card = candidates[0]
    if not card:
        return None, "TikHub 未返回该作品详情（可能已删除或为图文笔记）"

    v2 = card.get("video_info_v2") or {}
    streams = (v2.get("media") or {}).get("stream") or {}
    urls = []
    for fmt in ("h264", "av1", "h265"):
        for item in streams.get(fmt) or []:
            if isinstance(item, dict):
                if item.get("master_url"):
                    urls.append(item["master_url"])
                for bu in item.get("backup_urls") or []:
                    if bu:
                        urls.append(bu)
    if not urls:
        return None, "该小红书笔记无视频流（大概率是图文笔记）"

    user = card.get("user") or {}
    author = (user.get("nickname") or "").strip()
    raw_title = (card.get("title") or card.get("display_title") or "").strip()
    raw_desc = (card.get("desc") or "").strip()
    title_clean = clean_title(raw_title or raw_desc)
    fname = f"{title_clean}-{note_id}.mp4" if title_clean else f"{note_id}.mp4"
    target = os.path.join(out_dir, fname)

    if os.path.exists(target) and not force:
        item_meta = {
            "platform": "xiaohongshu",
            "id": note_id,
            "source_url": f"https://www.xiaohongshu.com/explore/{note_id}",
            "author": author,
            "title": raw_title or title_clean,
            "desc": raw_desc,
            "metrics": {
                "likes": card.get("liked_count"),
                "saves": card.get("collected_count"),
                "comments": card.get("comments_count"),
                "shares": card.get("shared_count"),
            },
            "download_channel": "tikhub(cached)",
        }
        write_sidecar_meta(target, item_meta)
        return {**item_meta, "note_id": note_id, "path": target, "skipped": True}, ""

    tmp = target + ".part.mp4"
    downloaded = False
    for murl in urls[:4]:
        r = subprocess.run(
            ["curl", "-sL", "--noproxy", "*", "--max-time", "120", "-A", BROWSER_UA, "-o", tmp, murl],
            capture_output=True, env=strip_proxy_env(), timeout=140,
        )
        if r.returncode == 0 and validate_mp4(tmp):
            os.replace(tmp, target)
            downloaded = True
            break
        if os.path.exists(tmp):
            os.remove(tmp)
    if not downloaded:
        return None, "TikHub 返回的视频直链下载失败"

    item_meta = {
        "platform": "xiaohongshu",
        "id": note_id,
        "source_url": f"https://www.xiaohongshu.com/explore/{note_id}",
        "author": author,
        "title": raw_title or title_clean,
        "desc": raw_desc,
        "metrics": {
            "likes": card.get("liked_count"),
            "saves": card.get("collected_count"),
            "comments": card.get("comments_count"),
            "shares": card.get("shared_count"),
        },
        "download_channel": "tikhub_bare_fallback($0.01)",
    }
    write_sidecar_meta(target, item_meta)
    return {**item_meta, "note_id": note_id, "path": target}, ""


def download_xhs(urls, out_dir, force=False, cookies_from="chrome", allow_paid_fallback=True):
    ytdlp = find_ytdlp()
    os.makedirs(out_dir, exist_ok=True)
    ok, failed = [], []
    chrome_spec = chrome_cookies_spec() if cookies_from == "chrome" else None

    for u in urls:
        real = expand_xhs_short(u)
        note_id, has_token = parse_xhs_url(real)
        print(f"↓ 小红书 {note_id or u[:40]}" + ("（带 token）" if has_token else "（纯裸链/无 token）"), file=sys.stderr)

        # 若同目录已有该 note_id 的视频且非 --force，直接复用，零网络零费用
        if note_id and not force:
            existing = next((os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.endswith(f"-{note_id}.mp4") or f == f"{note_id}.mp4"), None)
            if existing and validate_mp4(existing):
                print(f"⏭  已存在，跳过：{os.path.basename(existing)}", file=sys.stderr)
                side = pp.load_sidecar_meta(Path(existing))
                ok.append({**side, "note_id": note_id, "path": existing, "skipped": True})
                continue

        reasons = []
        item = None

        # 通道 1：yt-dlp（带有效 token 或未展开短链时先走无 Cookie，避免 macOS 弹钥匙串密码框；失败再尝试 Chrome Cookie）
        if ytdlp:
            if has_token or any(d in real.lower() for d in ("xhslink.com", "xhslink.cn")):
                item, err = xhs_ytdlp_try(ytdlp, real, note_id, out_dir, force, chrome_spec=None)
                if err:
                    reasons.append(f"yt-dlp(nocookie): {err}")
            if not item and chrome_spec:
                item, err = xhs_ytdlp_try(ytdlp, real, note_id, out_dir, force, chrome_spec=chrome_spec)
                if err:
                    reasons.append(f"yt-dlp({chrome_spec}): {err}")
        else:
            reasons.append("未安装 yt-dlp（运行 ./setup.sh --all 或 python3 scripts/bootstrap.py --all 一键安装）")

        # 通道 2：内置 XHS-Downloader（免费、免 Chrome cookie、带 ExploreData.db 元数据）
        if not item and has_token:
            print("  ↳ 切换内置 XHS-Downloader 兜底 …", file=sys.stderr)
            item, err = xhs_bundled_downloader_try(real, note_id, out_dir, force)
            if err:
                reasons.append(f"XHS-Downloader: {err}")

        # 通道 3：纯裸链 / 免费层受限时，自动走 TikHub app_v2（无需 xsec_token，$0.01/次）
        if not item and allow_paid_fallback and note_id:
            print("  ↳ 免费通道受限（纯裸链缺 xsec_token 或风控），启用 TikHub 兜底（$0.01）…", file=sys.stderr)
            item, err = xhs_tikhub_fallback(note_id, real, out_dir, force)
            if err:
                reasons.append(f"TikHub: {err}")

        if item:
            print(f"✅ {os.path.basename(item['path'])}  [{item.get('download_channel', '')}]", file=sys.stderr)
            ok.append(item)
        else:
            fix = (
                "免费通道需小红书 App「分享 → 复制链接」（带 xsec_token）；若坚持用纯裸链，请勿加 --no-paid-fallback 并配置环境变量 TIKHUB_API_KEY（或写入 ~/.config/baize-media-download/keys.env）。"
                if not has_token else
                "请确认该链接为视频笔记（非纯图文），或从 App 重新复制最新分享链接；也可以运行 ./setup.sh --with-xhs 启用 XHS-Downloader 备用通道。"
            )
            reason_str = " | ".join(reasons) or "所有通道均未取得视频流"
            failed.append({"input": u, "note_id": note_id, "reason": reason_str[:260], "fix": fix})
            print(f"✗ {note_id or u[:40]}：{reason_str[:200]}", file=sys.stderr)

    return ok, failed


# ---------------- B站 / YouTube（通用 yt-dlp 通道） ----------------

def download_ytdlp_generic(urls, platform_name: str, out_dir: str, force: bool = False, quality: str = "low"):
    ytdlp = find_ytdlp()
    os.makedirs(out_dir, exist_ok=True)
    ok, failed = [], []
    if not ytdlp:
        for u in urls:
            failed.append({
                "input": u,
                "reason": "未安装 yt-dlp",
                "fix": "运行 ./setup.sh --all 或 python3 scripts/bootstrap.py --all 一键安装依赖",
            })
        return ok, failed

    for u in urls:
        print(f"↓ {platform_name} {u[:60]}", file=sys.stderr)
        r_meta = subprocess.run(
            [ytdlp, "--no-warnings", "--no-playlist", "-J", u],
            capture_output=True, text=True, timeout=90,
        )
        if r_meta.returncode != 0 or not (r_meta.stdout or "").strip():
            tail = (r_meta.stderr or r_meta.stdout).strip().splitlines()
            failed.append({
                "input": u,
                "reason": (tail[-1][:200] if tail else "yt-dlp 获取视频信息失败"),
                "fix": "请确认链接可公开访问，或升级 yt-dlp（yt-dlp -U）",
            })
            continue
        try:
            meta = json.loads(r_meta.stdout)
        except ValueError:
            failed.append({"input": u, "reason": "yt-dlp 元数据解析失败"})
            continue

        vid = str(meta.get("id") or "").strip()
        author = (meta.get("uploader") or meta.get("channel") or "").strip()
        raw_title = (meta.get("title") or "").strip()
        raw_desc = (meta.get("description") or "").strip()
        title_clean = clean_title(raw_title, limit=40)
        author_clean = clean_title(author, limit=18)
        parts = [p for p in (author_clean, title_clean, vid) if p]
        fname = ("-".join(parts) if parts else "video") + ".mp4"
        target = os.path.join(out_dir, fname)

        if os.path.exists(target) and not force and validate_mp4(target):
            print(f"⏭  已存在，跳过：{os.path.basename(target)}", file=sys.stderr)
            side = pp.load_sidecar_meta(Path(target))
            ok.append({**side, "platform": platform_name, "id": vid, "path": target, "skipped": True})
            continue

        fmt_sel = "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]/best" if quality == "low" else "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        cmd = [ytdlp, "--no-warnings", "--no-playlist", "--no-part", "--merge-output-format", "mp4", "-f", fmt_sel]
        if force:
            cmd += ["--force-overwrites"]
        cmd += ["-o", target, u]
        r_dl = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        if r_dl.returncode == 0 and validate_mp4(target):
            item_meta = {
                "platform": platform_name,
                "id": vid,
                "source_url": meta.get("webpage_url") or u,
                "author": author,
                "title": raw_title or title_clean,
                "desc": raw_desc[:2000],
                "metrics": {
                    "likes": meta.get("like_count"),
                    "comments": meta.get("comment_count"),
                },
                "download_channel": f"yt-dlp({platform_name})",
            }
            write_sidecar_meta(target, item_meta)
            print(f"✅ {os.path.basename(target)}  [yt-dlp({platform_name})]", file=sys.stderr)
            ok.append({**item_meta, "path": target})
        else:
            tail = (r_dl.stderr or r_dl.stdout).strip().splitlines()
            failed.append({
                "input": u,
                "reason": (tail[-1][:200] if tail else "yt-dlp 下载失败"),
                "fix": "请检查网络或确认 ffmpeg 已安装（./setup.sh --all）",
            })
    return ok, failed


# ---------------- 抖音（支持分享文案 / 短链 / 纯链接 / modal_id / 纯 ID / 主页） ----------------

def video_height(path):
    ffprobe = env_utils.find_bin("ffprobe") or "ffprobe"
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=height", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=30)
        return int((r.stdout or "0").strip() or 0)
    except Exception:
        return 0


def compress_video(path, max_height=720, crf=28):
    ffmpeg = env_utils.find_bin("ffmpeg")
    if not ffmpeg:
        return None
    h = video_height(path)
    if not h or h <= max_height:
        return None
    before = os.path.getsize(path)
    tmp = path + ".cmp.mp4"
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", path,
           "-vf", f"scale=-2:{max_height}",
           "-c:v", "libx264", "-crf", str(crf), "-preset", "veryfast",
           "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", tmp]
    print(f"  压缩到 {max_height}p …", file=sys.stderr)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    except subprocess.TimeoutExpired:
        r = None
    if not r or r.returncode != 0 or not os.path.exists(tmp) or os.path.getsize(tmp) < 10240:
        if os.path.exists(tmp):
            os.remove(tmp)
        print("  压缩失败，保留原片", file=sys.stderr)
        return None
    after = os.path.getsize(tmp)
    if after >= before:
        os.remove(tmp)
        return None
    os.replace(tmp, path)
    print(f"  体积 {before/1048576:.0f}MB → {after/1048576:.0f}MB", file=sys.stderr)
    return path


def extract_douyin_id_quick(target: str) -> str:
    if DY_ID_RE.fullmatch(target):
        return target
    m = re.search(r"[?&]modal_id=(\d{18,20})", target) or re.search(r"/(?:share/)?(?:video|note)/(\d{18,20})", target)
    if m:
        return m.group(1)
    if "douyin.com" in target.lower():
        curl_bin = env_utils.find_bin("curl")
        if curl_bin:
            try:
                r = subprocess.run(
                    [curl_bin, "-sIL", "-o", os.devnull, "-w", "%{url_effective}", "--max-time", "15", "-A", MOBILE_UA, target],
                    capture_output=True, text=True, timeout=25,
                )
                eff = (r.stdout or "").strip()
                m2 = re.search(r"[?&]modal_id=(\d{18,20})", eff) or re.search(r"/(?:share/)?(?:video|note)/(\d{18,20})", eff)
                if m2:
                    return m2.group(1)
            except Exception:
                pass
    return ""


def douyin_tikhub_fallback(aweme_id: str, out_dir: str, force: bool):
    """抖音末级兜底：当浏览器被安全验证拦截时走 TikHub fetch_one_video（$0.001/次）。"""
    api_key = load_tikhub_key()
    if not api_key or not aweme_id:
        return None, "无 TIKHUB_API_KEY 或无法提取 aweme_id"
    try:
        raw = tikhub_get("/api/v1/douyin/app/v3/fetch_one_video", {"aweme_id": aweme_id}, api_key)
    except Exception as e:
        return None, f"TikHub 请求失败：{e}"

    aw = (raw.get("data") or {}).get("aweme_detail") or {}
    v = aw.get("video") or {}
    urls = (v.get("play_addr") or {}).get("url_list") or (v.get("download_addr") or {}).get("url_list") or []
    urls = [u for u in urls if isinstance(u, str) and u.startswith("http")]
    if not urls:
        return None, "TikHub 未返回抖音视频地址（可能是图文或已删除）"

    author = (aw.get("author") or {}).get("nickname") or "抖音作者"
    raw_desc = (aw.get("desc") or "").strip()
    title_clean = clean_title(re.split(r"[，,。.？?！!｜|；;\n]", raw_desc)[0], limit=24) or "抖音作品"
    author_clean = clean_title(author, limit=18) or "抖音作者"
    target = os.path.join(out_dir, f"{author_clean}-{title_clean}-{aweme_id}.mp4")

    if os.path.exists(target) and not force and validate_mp4(target):
        return {"id": aweme_id, "path": target, "skipped": True}, ""

    tmp = target + ".part.mp4"
    for murl in urls[:4]:
        r = subprocess.run(
            ["curl", "-sL", "--max-time", "120", "-H", "Referer: https://www.douyin.com/", "-A", BROWSER_UA, "-o", tmp, murl],
            capture_output=True, timeout=140,
        )
        if r.returncode == 0 and validate_mp4(tmp):
            os.replace(tmp, target)
            stats = aw.get("statistics") or {}
            item_meta = {
                "platform": "douyin",
                "id": aweme_id,
                "source_url": f"https://www.douyin.com/video/{aweme_id}",
                "author": author,
                "title": raw_desc.splitlines()[0][:80] if raw_desc else title_clean,
                "desc": raw_desc,
                "metrics": {
                    "likes": stats.get("digg_count"),
                    "comments": stats.get("comment_count"),
                    "saves": stats.get("collect_count"),
                    "shares": stats.get("share_count"),
                },
                "download_channel": "tikhub_douyin_fallback($0.001)",
            }
            write_sidecar_meta(target, item_meta)
            return {**item_meta, "path": target}, ""
        if os.path.exists(tmp):
            os.remove(tmp)
    return None, "TikHub 返回的抖音视频直链下载失败"


def download_douyin(urls, out_dir, limit=None, list_only=False, force=False, quality="low", allow_paid_fallback=True):
    if not os.path.isfile(DY_SCRIPT):
        die(f"找不到抖音下载脚本：{DY_SCRIPT}")

    os.makedirs(out_dir, exist_ok=True)
    cmd = [sys.executable, DY_SCRIPT, *urls, "--out", out_dir]
    if limit:
        cmd += ["--limit", str(limit)]
    if list_only:
        cmd += ["--list-only"]
    if force:
        cmd += ["--force"]
    cmd += ["--quality", quality]

    print(f"↓ 抖音 {len(urls)} 个目标（{quality} 档）", file=sys.stderr)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    sys.stderr.write(r.stdout[-3000:] if r.stdout else "")
    sys.stderr.write(r.stderr[-1500:] if r.stderr else "")

    produced, failed = [], []
    seen_paths = set()
    combined_lines = (r.stdout or "").splitlines() + (r.stderr or "").splitlines()
    for line in combined_lines:
        m = re.search(r"✅\s+(.+?\.mp4)", line)
        if m:
            p = os.path.join(out_dir, m.group(1))
            if p not in seen_paths and os.path.isfile(p):
                seen_paths.add(p)
                produced.append({"path": p, "skipped": False})
            continue
        m_skip = re.search(r"已存在，跳过:\s*(.+?\.mp4)", line)
        if m_skip:
            p = os.path.join(out_dir, m_skip.group(1).strip())
            if p not in seen_paths and os.path.isfile(p):
                seen_paths.add(p)
                produced.append({"path": p, "skipped": True})
            continue
        m2 = re.search(r"❌\s*(.+)", line)
        if m2:
            failed.append({"reason": m2.group(1).strip()})

    if r.returncode != 0 and not produced and not failed and not list_only:
        tail = [ln.strip() for ln in combined_lines if ln.strip()]
        failed.append({
            "reason": tail[-1][:240] if tail else f"douyin_fetch.py 异常退出（code={r.returncode}）",
            "fix": "请先运行 ./setup.sh --check 或 python3 scripts/bootstrap.py --check 检查 Node.js / Playwright / Chrome / ffmpeg 状态",
        })

    # 若单条抖音走浏览器失败且允许付费兜底，尝试 TikHub（$0.001）
    if failed and allow_paid_fallback and not list_only:
        still_failed = []
        for f_item in failed:
            m_id = re.match(r"(\d{18,20})\s*:", f_item["reason"])
            aid = m_id.group(1) if m_id else (extract_douyin_id_quick(urls[0]) if len(urls) == 1 else "")
            if aid:
                print(f"  ↳ 抖音 {aid} 免费通道失败，启用 TikHub 兜底（$0.001）…", file=sys.stderr)
                fb, err = douyin_tikhub_fallback(aid, out_dir, force)
                if fb:
                    print(f"✅ {os.path.basename(fb['path'])}  [tikhub_douyin_fallback]", file=sys.stderr)
                    produced.append(fb)
                    continue
                f_item["reason"] += f" | TikHub: {err}"
            still_failed.append(f_item)
        failed = still_failed

    if quality == "low" and not list_only:
        for item in produced:
            if not item.get("skipped") and item.get("path"):
                compress_video(item["path"])

    # 补齐 sidecar 元数据
    for item in produced:
        if item.get("path"):
            side = pp.load_sidecar_meta(Path(item["path"]))
            for k, v in side.items():
                item.setdefault(k, v)

    return produced, failed


# ---------------- 汇总与后处理编排 ----------------

def probe(path):
    if not os.path.isfile(path):
        return {}
    info = pp.probe_video(Path(path))
    if not info.get("duration") and not info.get("width"):
        return {}
    return {
        "size_mb": info["size_mb"],
        "duration": pp.fmt_mmss(info["duration"]),
        "resolution": f"{info['width']}x{info['height']}" if info["width"] else "",
        "audio": info["has_audio"],
    }


def main():
    ap = argparse.ArgumentParser(description="统一媒体下载、转写与知识库入库器：抖音 / 小红书 / B站 / YouTube")
    ap.add_argument("targets", nargs="+", help="链接 / 分享文案 / 纯ID / 本地mp4")
    ap.add_argument("--out", help="输出目录（默认按平台分到 ~/Downloads/）")
    ap.add_argument("--platform", choices=["auto", "douyin", "xiaohongshu", "bilibili", "youtube"], default="auto")
    ap.add_argument("--limit", type=int, help="抖音博主主页最多下几条")
    ap.add_argument("--list-only", action="store_true", help="抖音只列作品链接不下载")
    ap.add_argument("--force", action="store_true", help="已存在也重新下载/重跑后处理")
    ap.add_argument("--no-cookies", action="store_true", help="小红书不读 Chrome 登录态")
    ap.add_argument("--no-paid-fallback", action="store_true", help="严禁 TikHub 付费兜底（纯免费通道）")
    ap.add_argument("--quality", choices=["low", "high"], default="low",
                    help="画质档：low 720p 省空间（默认）、high 原片画质")
    # 后处理与吸收管线
    ap.add_argument("--transcribe", "-t", action="store_true", help="下载后自动用本地 Whisper 语音转文字")
    ap.add_argument("--frames", "-f", action="store_true", help="下载后自动生成画面拆解故事板")
    ap.add_argument("--grid", choices=["3x3", "4x1"], default="3x3", help="故事板格数（默认 3x3）")
    ap.add_argument("--ingest", action="store_true", help="一键快捷模式：等价 --transcribe --frames")
    ap.add_argument("--to-vault", action="store_true", help="将转写与元数据自动落盘为知识库 Markdown 笔记并自动刷新索引")
    ap.add_argument("--vault-root", default=None, help="知识库根目录（默认自动探测或 ~/Documents/Obsidian Vault，缺失时自动自建）")
    ap.add_argument("--vault-dir", default=None, help="自定义收件箱目录（也可用环境变量 MEDIA_DOWNLOAD_VAULT_DIR）")
    ap.add_argument("--vault-domain", default="", help="可选主领域标签（如 AI / 内容创作 / 效率工具 等任意文本）")
    ap.add_argument("--tags", default="", help="可选知识库标签（逗号分隔，如 AI,工作流,Obsidian）")
    ap.add_argument("--summary", default="", help="可选一句话核心结论（用于知识库索引速查）")
    ap.add_argument("--no-reindex", action="store_true", help="入库后暂不自动重建索引")
    ap.add_argument("--whisper-model", default=None, help="Whisper 模型路径或简写（large/medium/small）")
    ap.add_argument("--language", default="zh", help="Whisper 语言（默认 zh）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON 汇总")
    args = ap.parse_args()

    do_transcribe = args.transcribe or args.ingest or args.to_vault
    do_frames = args.frames or args.ingest
    allow_paid = not args.no_paid_fallback

    raw = extract_targets(args.targets)
    buckets = {"douyin": [], "xiaohongshu": [], "bilibili": [], "youtube": [], "local": [], "unknown": []}
    for t in raw:
        p = detect_platform(t) if args.platform == "auto" else (detect_platform(t) if os.path.isfile(t) else args.platform)
        buckets[p if p in buckets else "unknown"].append(t)

    if buckets["unknown"]:
        print(f"⚠ 无法识别平台，已跳过：{buckets['unknown']}", file=sys.stderr)

    result = {
        "douyin": {"ok": [], "failed": []},
        "xiaohongshu": {"ok": [], "failed": []},
        "bilibili": {"ok": [], "failed": []},
        "youtube": {"ok": [], "failed": []},
        "local": {"ok": [], "failed": []},
    }

    if buckets["douyin"]:
        out = args.out or DEFAULT_OUT["douyin"]
        ok, failed = download_douyin(
            buckets["douyin"], out, args.limit, args.list_only,
            args.force, args.quality, allow_paid_fallback=allow_paid,
        )
        result["douyin"] = {"ok": ok, "failed": failed, "out": out}

    if buckets["xiaohongshu"]:
        out = args.out or DEFAULT_OUT["xiaohongshu"]
        ok, failed = download_xhs(
            buckets["xiaohongshu"], out, args.force,
            None if args.no_cookies else "chrome",
            allow_paid_fallback=allow_paid,
        )
        result["xiaohongshu"] = {"ok": ok, "failed": failed, "out": out}

    for gplat in ("bilibili", "youtube"):
        if buckets[gplat]:
            out = args.out or DEFAULT_OUT[gplat]
            ok, failed = download_ytdlp_generic(buckets[gplat], gplat, out, args.force, args.quality)
            result[gplat] = {"ok": ok, "failed": failed, "out": out}

    if buckets["local"]:
        result["local"] = {
            "ok": [{"path": p, "download_channel": "local"} for p in buckets["local"]],
            "failed": [],
            "out": os.path.dirname(buckets["local"][0]),
        }

    # 统一探测 + 按需执行 Whisper 转写 / 画面抽帧 / 知识库落盘与自动建索引
    for plat in ("douyin", "xiaohongshu", "bilibili", "youtube", "local"):
        for item in result[plat]["ok"]:
            pth = item.get("path")
            if not pth or not os.path.isfile(pth):
                continue
            item.update(probe(pth))
            if do_transcribe or do_frames or args.to_vault:
                pp_res = pp.process_video(
                    Path(pth),
                    transcribe=do_transcribe,
                    frames=do_frames,
                    grid=args.grid,
                    to_vault=args.to_vault,
                    vault_dir=args.vault_dir,
                    vault_root=args.vault_root,
                    vault_domain=args.vault_domain,
                    vault_tags=args.tags,
                    vault_summary=args.summary,
                    whisper_model=args.whisper_model,
                    language=args.language,
                    meta=item,
                    force=args.force,
                    auto_reindex=not args.no_reindex,
                )
                if "transcript" in pp_res:
                    item["transcript"] = pp_res["transcript"]
                if "storyboard" in pp_res:
                    item["storyboard"] = pp_res["storyboard"]
                if "vault" in pp_res:
                    item["vault"] = pp_res["vault"]
                if "analysis_json" in pp_res:
                    item["analysis_json"] = pp_res["analysis_json"]

    total = sum(len(result[p]["ok"]) for p in result)
    bad = sum(len(result[p]["failed"]) for p in result)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if total == 0 and bad > 0:
            sys.exit(1)
        return

    print(f"\n完成：成功 {total} 条，失败 {bad} 条")
    for plat in ("douyin", "xiaohongshu", "bilibili", "youtube", "local"):
        d = result[plat]
        if d["ok"]:
            print(f"  [{plat}] → {d.get('out', '')}")
            for it in d["ok"]:
                name = os.path.basename(it["path"]) if it.get("path") else it.get("note_id", "")
                meta = " / ".join(str(x) for x in [
                    f"{it['size_mb']}MB" if it.get("size_mb") is not None else "",
                    it.get("duration", ""),
                    it.get("resolution", ""),
                    it.get("download_channel", ""),
                ] if x not in ("", None))
                print(f"    ✅ {name}" + (f"  ({meta})" if meta else ""))
                tr = it.get("transcript") or {}
                if tr.get("status") == "ok":
                    print(f"       🎙 转写：{os.path.basename(tr['txt_path'])}（{tr.get('char_count', 0)} 字 / {tr.get('chars_per_min', 0)} 字/分）")
                elif tr:
                    print(f"       ⚠ 转写：{tr.get('reason')}")
                    if tr.get("fix"):
                        print(f"          → {tr['fix']}")
                sb = it.get("storyboard") or {}
                if sb.get("status") == "ok":
                    print(f"       🎞 故事板：{os.path.basename(sb['path'])}")
                vb = it.get("vault") or {}
                if vb.get("path"):
                    print(f"       📚 知识库：{vb['path']}（{vb['status']}）")
                    if vb.get("index"):
                        cnt = vb["index"].get("counts") or {}
                        print(f"       🗂 索引已更新（知识卡 {cnt.get('cards', 0)} 张 · 原始资料 {cnt.get('inbox', 0)} 篇）｜快速检索：python3 scripts/kb.py search \"关键词\"")
        for it in d["failed"]:
            print(f"    ❌ {it.get('note_id', '')} {it.get('reason', '')}")
            if it.get("fix"):
                print(f"       → {it['fix']}")
    if total == 0 and bad > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()

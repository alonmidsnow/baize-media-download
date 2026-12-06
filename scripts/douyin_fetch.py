#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations
"""
抖音视频下载器（单条 / 博主主页批量）

用法:
    douyin_fetch.py <链接或视频ID> [更多链接...] [--out DIR] [--limit N] [--list-only] [--force]

支持的链接:
    https://v.douyin.com/xxxx/                分享短链
    https://www.douyin.com/video/7xxxxxxxx   视频页
    https://www.iesdouyin.com/share/video/.. 分享页
    https://www.douyin.com/user/MS4wLj...    博主主页（批量下载）
    纯数字 19 位                              视频 ID

说明:
    优先用本 skill 自带的 douyin_js/（playwright + 系统 Chrome）直取作品数据，
    必要时从浏览器播放页抓流。所有依赖都在本目录内，不引用外部项目。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)
import env_utils  # noqa: E402

env_utils.enrich_path()

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
DEFAULT_OUT = os.path.expanduser(os.environ.get("MEDIA_DOWNLOAD_OUT_DOUYIN") or "~/Downloads/抖音下载")
AB = env_utils.find_bin("agent-browser")
# 抖音抓取的 JS 与 npm 依赖一律放在本 skill 目录内，不引用任何外部项目路径。
# 换机器 / 打包给别人时，只需 `./setup.sh` 或 `python3 scripts/bootstrap.py` 一次。
JS_DIR = os.path.join(SCRIPTS_DIR, "douyin_js")
BROWSER_USED = False


# ---------- 基础工具 ----------

def run(cmd, timeout=180, check=False):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if check and r.returncode != 0:
            raise RuntimeError(f"命令失败: {' '.join(cmd)}\n{r.stderr[:300]}")
        return r.stdout
    except subprocess.TimeoutExpired:
        return ""


def ab(*args, timeout=180):
    global BROWSER_USED
    if not AB:
        raise RuntimeError("浏览器抓流需要 agent-browser")
    BROWSER_USED = True
    return run([AB, *args], timeout=timeout)


def curl(url, out=None, timeout=300, head=False):
    curl_bin = env_utils.find_bin("curl") or "curl"
    cmd = [curl_bin, "-sL", "--max-time", str(timeout),
           "-H", "Referer: https://www.douyin.com/",
           "-A", UA]
    if head:
        cmd += ["-o", os.devnull, "-w", "%{http_code} %{size_download} %{content_type}"]
    if out:
        cmd += ["-o", out]
    cmd.append(url)
    return run(cmd, timeout=timeout + 20)


def sanitize(name, limit=40):
    name = re.sub(r"[\\/:*?\"<>|\n\r\t#@]", "", name or "").strip()
    name = re.sub(r"\s+", "_", name)
    return name[:limit] or "未命名"


def short_title(title, limit=24):
    """只取标题第一句，避免文件名过长"""
    if not title:
        return ""
    head = re.split(r"[，,。.？?！!｜|；;]", title)[0]
    return sanitize(head, limit)


# ---------- 链接解析 ----------

def resolve(url):
    """返回 ('video', video_id) 或 ('user', sec_uid)。优先识别单条视频（含 modal_id / note / share），再判主页。"""
    url = url.strip()
    if re.fullmatch(r"\d{18,20}", url):
        return "video", url
    # 先匹配单条视频形态（避免 /user/xxx?modal_id=123 被误判为主页）
    m = re.search(r"[?&]modal_id=(\d{18,20})", url)
    if m:
        return "video", m.group(1)
    m = re.search(r"/(?:share/)?(?:video|note)/(\d{18,20})", url)
    if m:
        return "video", m.group(1)
    m = re.search(r"/user/([A-Za-z0-9_\-]{20,})", url)
    if m:
        return "user", m.group(1)
    # 短链：支持多跳跳转（-L），拿最终 URL
    curl_bin = env_utils.find_bin("curl") or "curl"
    loc = run([curl_bin, "-sIL", "-o", os.devnull, "-w", "%{url_effective}",
               "--max-time", "20", "-A", MOBILE_UA, url]).strip()
    if not loc or loc == url:
        loc = run([curl_bin, "-s", "-o", os.devnull, "-w", "%{redirect_url}",
                   "--max-time", "20", "-A", MOBILE_UA, url]).strip()
    m = re.search(r"[?&]modal_id=(\d{18,20})", loc or "")
    if m:
        return "video", m.group(1)
    m = re.search(r"/(?:share/)?(?:video|note)/(\d{18,20})", loc or "")
    if m:
        return "video", m.group(1)
    m = re.search(r"/user/([A-Za-z0-9_\-]{20,})", loc or "")
    if m:
        return "user", m.group(1)
    raise SystemExit(f"❌ 无法解析链接: {url}")


# ---------- 页面信息 ----------

META_JS = r"""(() => {
  let author = '';
  for (const e of document.querySelectorAll('div,span')) {
    const t = (e.textContent || '').trim();
    if (!t || t.length > 60) continue;
    const m = t.match(/^(.{1,20}?)粉丝[0-9.]+[万w]?获赞/);
    if (m) { author = m[1].trim(); break; }
  }
  const title = (document.title || '').replace(/\s*-\s*抖音$/, '');
  return JSON.stringify({author, title});
})()"""


def page_meta():
    raw = ab("eval", META_JS, timeout=60).strip()
    author, title = "", ""
    for _ in range(3):
        try:
            data = json.loads(raw)
        except Exception:
            break
        if isinstance(data, str):
            raw = data
            continue
        if isinstance(data, dict):
            author, title = data.get("author", ""), data.get("title", "")
            break
    return author, title


def ensure_playing():
    """确保 video 元素在播（headless 不会自动播）"""
    ab("eval", "(async () => { const v = document.querySelector('video'); "
               "if (!v) return 'no'; v.muted = true; try { await v.play(); } catch(e) {} "
               "return v.paused ? 'paused' : 'playing'; })()", timeout=60)


def wait_video_ready(rounds=3):
    for i in range(rounds):
        has = ab("eval", "(() => !!document.querySelector('video'))()", timeout=45)
        if "true" in has:
            ensure_playing()
            ab("wait", "3500", timeout=60)
            return True
        ab("wait", "3000", timeout=60)
    return False


# ---------- 抓流与下载 ----------

def pick_streams(quality="low"):
    """返回 (video_url, audio_url)；video_url 可能是含音轨的渐进式 mp4

    quality="low"  取体积最小的档（拆解视频、分析文案够用，省空间）
    quality="high" 取体积最大的档（要原片画质时用）
    """
    src = ab("eval", "(() => { const v = document.querySelector('video'); "
                     "return v ? (v.currentSrc || v.src || '') : ''; })()", timeout=45).strip().strip('"')
    progressive = src if src.startswith("http") else None

    dump = ab("network", "requests", timeout=120)
    vids = sorted(set(re.findall(r"https://[^\s\"'\\]*media-video[^\s\"'\\]*", dump)))
    auds = sorted(set(re.findall(r"https://[^\s\"'\\]*media-audio[^\s\"'\\]*", dump)))

    best = None
    if vids:
        sizes = []
        for u in vids[:5]:
            out = curl(u, head=True, timeout=30)
            m = re.match(r"(\d{3})\s+(\d+)", out or "")
            if m and m.group(1) == "200":
                sizes.append((int(m.group(2)), u))
        if sizes:
            sizes.sort()                      # 按体积升序
            best = sizes[0][1] if quality == "low" else sizes[-1][1]
        else:
            best = vids[0]
    return (best or progressive), (auds[0] if auds else None)


def write_sidecar_meta(video_path, meta):
    """在 MP4 同目录保存干净的元数据 JSON，供后续转写与知识库入库复用。"""
    try:
        meta_path = os.path.splitext(video_path)[0] + ".meta.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def download_via_js(video_id, out_dir):
    """用本 skill 自带的 douyin_js（playwright + 自动浏览器降级）取作品页 aweme_detail，直接下 MP4。"""
    node = env_utils.find_bin("node")
    script = os.path.join(JS_DIR, "download-douyin-video.js")
    if not node:
        return None, None, "未找到 Node.js（运行 ./setup.sh --all 或安装 Node.js >= 18）"
    if not os.path.isfile(script):
        return None, None, f"缺少内置脚本 {script}"
    if not os.path.isdir(os.path.join(JS_DIR, "node_modules", "playwright")):
        return None, None, "缺少 playwright 依赖，请运行 ./setup.sh --all 或 python3 scripts/bootstrap.py --all"
    try:
        sub_env = env_utils.enrich_path(dict(os.environ))
        ffprobe_bin = env_utils.find_bin("ffprobe")
        curl_bin = env_utils.find_bin("curl")
        if ffprobe_bin:
            sub_env["FFPROBE_BIN"] = ffprobe_bin
        if curl_bin:
            sub_env["CURL_BIN"] = curl_bin
        result = subprocess.run(
            [node, script, video_id, os.path.abspath(out_dir)],
            cwd=JS_DIR, env=sub_env, capture_output=True, text=True, timeout=260,
        )
        if result.returncode:
            return None, None, (result.stderr.strip().splitlines() or ["内置 JS 下载失败"])[0]
        data = json.loads(result.stdout)
        target = data["videoPath"]
        if data["videoId"] != video_id or not os.path.isfile(target):
            return None, None, "内置 JS 未生成匹配的下载文件"
        meta = {
            "platform": "douyin",
            "id": video_id,
            "source_url": f"https://www.douyin.com/video/{video_id}",
            "author": data.get("author") or "",
            "title": data.get("title") or "",
            "desc": data.get("desc") or "",
            "metrics": {
                "likes": data.get("likes"),
                "comments": data.get("comments"),
                "saves": data.get("saves"),
                "shares": data.get("shares"),
            },
            "download_channel": "douyin_js",
        }
        write_sidecar_meta(target, meta)
        return target, meta, ""
    except subprocess.TimeoutExpired:
        return None, None, "内置 JS 下载超时"
    except (OSError, ValueError, KeyError) as error:
        return None, None, str(error)


def download_one(video_id, out_dir, force=False, quality="low"):
    """quality 只作标记，真正的降码率由 media-download/scripts/dl.py 下载后转码完成。
    抖音网页只暴露一档流，API 也不给播放地址，这里没有可选的码率档。"""
    if not force:
        for f in os.listdir(out_dir):
            if f.endswith(f"-{video_id}.mp4"):
                existing = os.path.join(out_dir, f)
                print(f"⏭  已存在，跳过: {f}")
                return existing

    target, _meta, reason = download_via_js(video_id, out_dir)
    if target:
        print(f"✅ {os.path.basename(target)}（内置 JS）")
        return target
    if not AB or any(word in reason for word in ("安全验证", "要求登录", "不是视频")):
        raise RuntimeError(reason)
    print(f"内置 JS 未完成（{reason}），尝试浏览器播放抓流。")

    ab("open", f"https://www.douyin.com/video/{video_id}", timeout=180)
    ab("wait", "5000", timeout=60)
    if not wait_video_ready():
        raise RuntimeError("页面没出现 video 元素（可能被登录墙/验证码拦截）")

    author, title = page_meta()
    vurl, aurl = pick_streams(quality)
    if not vurl:
        # 重试一次：reload 再催播
        ab("reload", timeout=120)
        ab("wait", "4000", timeout=60)
        wait_video_ready()
        vurl, aurl = pick_streams(quality)
    if not vurl:
        raise RuntimeError("没抓到媒体流地址（反爬或网络问题）")

    tmp_dir = tempfile.gettempdir()
    tmp_v = os.path.join(tmp_dir, f"dydl_{video_id}_v.m4s")
    tmp_a = os.path.join(tmp_dir, f"dydl_{video_id}_a.m4s")
    curl(vurl, out=tmp_v)
    if not os.path.exists(tmp_v) or os.path.getsize(tmp_v) < 10000:
        raise RuntimeError("视频流下载失败")
    if aurl:
        curl(aurl, out=tmp_a)

    base = f"{sanitize(author, 20)}-{short_title(title)}-{video_id}"
    target = os.path.join(out_dir, base + ".mp4")
    has_audio = os.path.exists(tmp_a) and os.path.getsize(tmp_a) > 5000

    if has_audio:
        ffmpeg_bin = env_utils.find_bin("ffmpeg") or "ffmpeg"
        r = subprocess.run([ffmpeg_bin, "-y", "-loglevel", "error",
                            "-i", tmp_v, "-i", tmp_a, "-c", "copy", target],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg 合并失败: " + r.stderr[:200])
    else:
        shutil.move(tmp_v, target)

    for f in (tmp_v, tmp_a):
        if os.path.exists(f):
            os.remove(f)

    write_sidecar_meta(target, {
        "platform": "douyin",
        "id": video_id,
        "source_url": f"https://www.douyin.com/video/{video_id}",
        "author": author,
        "title": title,
        "desc": title,
        "download_channel": "agent_browser",
    })
    dur = probe_duration(target)
    size = os.path.getsize(target) / 1024 / 1024
    print(f"✅ {os.path.basename(target)}  {size:.1f}MB  {dur}")
    return target


def probe_duration(path):
    ffprobe_bin = env_utils.find_bin("ffprobe") or "ffprobe"
    out = run([ffprobe_bin, "-v", "error", "-show_entries", "format=duration",
               "-of", "default=noprint_wrappers=1:nokey=1", path], timeout=60).strip()
    try:
        s = int(float(out))
        return f"{s // 60}分{s % 60}秒"
    except Exception:
        return "时长未知"


# ---------- 博主主页 ----------

LIST_JS = r"""(() => {
  const ids = [];
  document.querySelectorAll('a[href*="/video/"]').forEach(a => {
    const m = (a.getAttribute('href') || '').match(/\/video\/(\d{18,20})/);
    if (m) ids.push(m[1]);
  });
  return JSON.stringify([...new Set(ids)]);
})()"""

# 从视频页找作者主页：作者块的文字形如「昵称粉丝7.0万获赞44.4万」
AUTHOR_JS = r"""(() => {
  let node = null;
  for (const e of document.querySelectorAll('div,span')) {
    const t = (e.textContent || '').trim();
    if (t.length < 60 && /^(.{1,20}?)粉丝[0-9.]+[万w]?获赞/.test(t)) { node = e; break; }
  }
  if (!node) return '';
  const a = node.querySelector('a[href*="/user/"]');
  if (a) return a.getAttribute('href');
  let p = node;
  for (let i = 0; i < 8 && p; i++) {
    if (p.tagName === 'A' && (p.getAttribute('href') || '').includes('/user/')) return p.getAttribute('href');
    p = p.parentElement;
  }
  return '';
})()"""


def author_sec_of(video_id):
    """打开视频页，返回作者 sec_uid"""
    ab("open", f"https://www.douyin.com/video/{video_id}", timeout=180)
    ab("wait", "5000", timeout=60)
    href = ab("eval", AUTHOR_JS, timeout=60).strip().strip('"')
    m = re.search(r"/user/([A-Za-z0-9_\-]{20,})", href)
    return m.group(1) if m else None


def list_user_videos(sec_uid, scroll_rounds=6, limit=30):
    ab("open", f"https://www.douyin.com/user/{sec_uid}", timeout=180)
    ab("wait", "5000", timeout=60)
    seen = []
    for _ in range(scroll_rounds):
        raw = ab("eval", LIST_JS, timeout=60).strip()
        try:
            ids = json.loads(raw)
            if isinstance(ids, str):
                ids = json.loads(ids)
        except Exception:
            ids = []
        for i in ids:
            if i not in seen:
                seen.append(i)
        if len(seen) >= limit:
            break
        ab("scroll", "down", "2400", timeout=60)
        ab("wait", "2200", timeout=60)
    return seen[:limit]


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description="抖音视频下载器")
    ap.add_argument("urls", nargs="+", help="抖音链接 / 视频ID / 博主主页")
    ap.add_argument("--out", default=DEFAULT_OUT, help=f"保存目录（默认 {DEFAULT_OUT}）")
    ap.add_argument("--limit", type=int, default=20, help="主页模式最多下多少条（默认 20）")
    ap.add_argument("--scroll", type=int, default=6, help="主页模式滚动轮数（默认 6）")
    ap.add_argument("--list-only", action="store_true", help="只列出主页视频ID，不下载")
    ap.add_argument("--user-of", action="store_true",
                    help="传视频链接时，改为下载该视频作者的整个主页")
    ap.add_argument("--force", action="store_true", help="已存在也重新下载")
    ap.add_argument("--quality", choices=["low", "high"], default="low",
                    help="画质档位：low 取最小体积（默认，拆解/析文案够用）；high 取最大体积")
    args = ap.parse_args()

    if not env_utils.find_bin("ffmpeg"):
        raise SystemExit("❌ 缺少 ffmpeg（请运行 ./setup.sh --all 或 python3 scripts/bootstrap.py --all 一键安装）")

    os.makedirs(args.out, exist_ok=True)
    jobs = []
    for u in args.urls:
        kind, ident = resolve(u)
        if kind == "video" and args.user_of:
            sec = author_sec_of(ident)
            if not sec:
                print(f"⚠️  取不到 {ident} 的作者主页，按单条下载处理")
                jobs.append((kind, ident, u))
            else:
                print(f"🔗 作者主页: https://www.douyin.com/user/{sec}")
                jobs.append(("user", sec, u))
            continue
        jobs.append((kind, ident, u))

    total_ok, failures = 0, []
    try:
        for kind, ident, u in jobs:
            if kind == "user":
                ids = list_user_videos(ident, args.scroll, args.limit)
                print(f"👤 主页共抓到 {len(ids)} 条视频")
                if args.list_only:
                    for i in ids:
                        print(f"  https://www.douyin.com/video/{i}")
                    continue
                for vid in ids:
                    try:
                        if download_one(vid, args.out, args.force, args.quality):
                            total_ok += 1
                    except Exception as e:
                        print(f"❌ {vid}: {e}")
                        failures.append(vid)
            else:
                if args.list_only:
                    print(f"  https://www.douyin.com/video/{ident}")
                    continue
                try:
                    if download_one(ident, args.out, args.force, args.quality):
                        total_ok += 1
                except Exception as e:
                    print(f"❌ {ident}: {e}")
                    failures.append(ident)
    finally:
        if BROWSER_USED:
            ab("close", timeout=60)

    print(f"\n完成：成功 {total_ok} 条，失败 {len(failures)} 条")
    if failures:
        print("失败列表：" + ", ".join(failures))
    print(f"保存目录：{args.out}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

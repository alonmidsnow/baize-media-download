#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
媒体后处理引擎（自包含于 scripts/）：
1. Whisper 本地语音转文字（whisper-cli + ggml-large-v3-turbo-q5_0.bin，Metal 失败自动退 CPU）
   输出 .txt / .srt / .analysis.json（含实测语速、前5秒、前15秒、结尾12秒钩子）
2. 自适应横竖屏画面抽帧故事板（3x3 九宫格 / 4x1 四帧快查）
   自动调用带 Pillow 的本机 Python 绘时间戳标题，无 Pillow 时自动降级纯 ffmpeg tile 拼图
3. Obsidian 知识库标准化落盘（默认写入收件箱目录，支持 --vault-dir 或环境变量 MEDIA_DOWNLOAD_VAULT_DIR 自定义）
   生成含 YAML Frontmatter、来源数据、开头收尾速览、原始转写与 AI 处理备注骨架的 .md 笔记

可独立运行，也由 dl.py 在下载后自动调用：
    python3 post_process.py <video.mp4> --transcribe --frames --to-vault
"""

import argparse
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

TZ_SH = timezone(timedelta(hours=8))
DEFAULT_WHISPER_MODEL = Path(
    os.environ.get("WHISPER_MODEL_PATH")
    or (Path.home() / ".local" / "share" / "whisper" / "models" / "ggml-large-v3-turbo-q5_0.bin")
).expanduser()
FALLBACK_WHISPER_MODELS = [
    DEFAULT_WHISPER_MODEL,
    Path.home() / ".local" / "share" / "whisper" / "models" / "ggml-large-v3-turbo-q5_0.bin",
    Path.home() / ".local" / "share" / "whisper" / "models" / "ggml-medium.bin",
    Path.home() / ".local" / "share" / "whisper" / "models" / "ggml-small.bin",
]
DEFAULT_VAULT_INBOX = Path(
    os.environ.get("MEDIA_DOWNLOAD_VAULT_DIR")
    or (Path.home() / "Documents" / "Obsidian Vault" / "01-收件箱")
).expanduser()

FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
]

# 可选自定义页脚：通过环境变量 MEDIA_DOWNLOAD_VAULT_FOOTER 注入，默认留空
OPTIONAL_VAULT_FOOTER = (os.environ.get("MEDIA_DOWNLOAD_VAULT_FOOTER") or "").strip()


# ---------------- 基础探测 ----------------

def probe_video(video_path: Path) -> dict:
    r = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=codec_type,width,height,bit_rate",
            "-show_entries", "format=duration,size",
            "-of", "json", str(video_path),
        ],
        capture_output=True, text=True, timeout=30,
    )
    if r.returncode != 0:
        return {"duration": 0.0, "width": 0, "height": 0, "has_audio": False, "size_mb": 0.0}
    d = json.loads(r.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in d.get("streams", []))
    dur = float((d.get("format") or {}).get("duration") or 0.0)
    size = float((d.get("format") or {}).get("size") or 0.0)
    return {
        "duration": dur,
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "has_audio": has_audio,
        "size_mb": round(size / 1048576, 2) if size else 0.0,
    }


def load_sidecar_meta(video_path: Path) -> dict:
    meta_path = video_path.with_suffix(".meta.json")
    if meta_path.is_file():
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {}


def classify_duration_band(dur: float) -> str:
    if dur <= 0:
        return "未知"
    if dur <= 50:
        return "超短快爆（≤50s）"
    if dur <= 300:
        return "中短单点（1–5min）"
    if dur <= 600:
        return "中长实操（5–10min）"
    return "超级保姆长教程（>10min）"


def fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60}:{s % 60:02d}"


# ---------------- 1. Whisper 自动转写 ----------------

def find_whisper_model(explicit=None):
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return p
        # 支持简写：large / medium / small
        short_map = {
            "large": "ggml-large-v3-turbo-q5_0.bin",
            "turbo": "ggml-large-v3-turbo-q5_0.bin",
            "medium": "ggml-medium.bin",
            "small": "ggml-small.bin",
        }
        if explicit.lower() in short_map:
            cand = Path.home() / ".local" / "share" / "whisper" / "models" / short_map[explicit.lower()]
            if cand.is_file():
                return cand
    for cand in FALLBACK_WHISPER_MODELS:
        if cand.is_file():
            return cand
    return None


HALLUCINATION_PATTERNS = [
    r"字幕志愿者",
    r"请不吝点赞",
    r"订阅.*转发",
    r"优优独播剧场",
    r"明镜与点点",
    r"中文字幕(?:提供|制作)",
    r"字幕由.*提供",
    r"Amara\.org",
    r"^谢谢(?:大家)?(?:观看|收看)[！!。.]?$",
    r"^感谢(?:大家)?(?:观看|收看)[！!。.]?$",
]
HALLUCINATION_RE = re.compile("|".join(HALLUCINATION_PATTERNS), re.IGNORECASE)


def parse_srt_metrics(srt_text: str, duration: float) -> dict:
    blocks = re.split(r"\n\s*\n", (srt_text or "").strip())
    segs = []
    filtered_hallucinations = 0
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(lines) >= 3 and "-->" in lines[1]:
            m = re.match(
                r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)",
                lines[1],
            )
            if m:
                t1 = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0
                t2 = int(m.group(5)) * 3600 + int(m.group(6)) * 60 + int(m.group(7)) + int(m.group(8)) / 1000.0
                txt = " ".join(lines[2:]).strip()
                if not txt:
                    continue
                if HALLUCINATION_RE.search(txt):
                    filtered_hallucinations += 1
                    continue
                segs.append((t1, t2, txt))
    full_txt = "".join(s[2] for s in segs)
    char_count = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", full_txt))
    dur = float(duration or 0.0)
    cpm = round(char_count / (dur / 60.0)) if dur > 0 else 0
    cps = round(char_count / dur, 2) if dur > 0 else 0.0
    if cpm >= 390:
        pacing_band = "极限去气口/高频压迫（≥390字/分）"
    elif cpm >= 320:
        pacing_band = "高完播紧凑口播（320–389字/分）"
    elif cpm > 0:
        pacing_band = "稳健讲解/陪跑节奏（<320字/分）"
    else:
        pacing_band = "纯画面/纯音乐（无有效口播，请结合故事板看屏显字卡）"

    return {
        "segment_count": len(segs),
        "char_count": char_count,
        "chars_per_min": cpm,
        "chars_per_sec": cps,
        "pacing_band": pacing_band,
        "filtered_hallucinations": filtered_hallucinations,
        "first_5s": " ".join(s[2] for s in segs if s[0] < 5.5).strip(),
        "first_15s": " ".join(s[2] for s in segs if s[0] < 15.5).strip(),
        "last_12s": " ".join(s[2] for s in segs if s[1] > max(0.0, dur - 13.0)).strip(),
        "clean_text": "\n".join(s[2] for s in segs),
    }


def transcribe_video(
    video_path: Path,
    model: str = None,
    language: str = "zh",
    prompt: str = "以下是一段简体中文短视频口播或教程内容，请使用简体中文标点输出。",
    force: bool = False,
) -> dict:
    whisper_bin = shutil.which("whisper-cli")
    if not whisper_bin:
        return {"status": "unavailable", "reason": "未找到 whisper-cli（brew install whisper-cpp）"}
    model_path = find_whisper_model(model)
    if not model_path:
        return {"status": "unavailable", "reason": f"未找到 Whisper 模型文件（默认 {DEFAULT_WHISPER_MODEL}）"}

    info = probe_video(video_path)
    if not info.get("has_audio"):
        return {"status": "no_audio", "reason": "视频不含音轨"}

    prefix = video_path.with_suffix("")
    srt_path = Path(f"{prefix}.srt")
    txt_path = Path(f"{prefix}.txt")

    reused = False
    if srt_path.is_file() and txt_path.is_file() and not force:
        reused = True
    else:
        with tempfile.TemporaryDirectory(prefix="md_wav_") as td:
            wav_path = Path(td) / "audio.wav"
            r_wav = subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error", "-i", str(video_path),
                    "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path),
                ],
                capture_output=True, text=True, timeout=180,
            )
            if r_wav.returncode != 0 or not wav_path.is_file():
                return {"status": "error", "reason": f"提取音轨失败：{r_wav.stderr[:200]}"}

            base_cmd = [
                whisper_bin, "-m", str(model_path), "-l", language,
                "-sns", "-nth", "0.65",
                "-f", str(wav_path), "-osrt", "-otxt", "-of", str(prefix),
            ]
            if prompt:
                base_cmd += ["--prompt", prompt]
            r = subprocess.run(base_cmd, capture_output=True, text=True, timeout=600)
            if r.returncode != 0 or not srt_path.is_file():
                cpu_cmd = [whisper_bin, "--no-gpu"] + base_cmd[1:]
                r2 = subprocess.run(cpu_cmd, capture_output=True, text=True, timeout=900)
                if r2.returncode != 0 or not srt_path.is_file():
                    return {"status": "error", "reason": f"whisper-cli 失败：{(r2.stderr or r.stderr)[:240]}"}

    srt_text = srt_path.read_text(encoding="utf-8", errors="ignore")
    metrics = parse_srt_metrics(srt_text, info["duration"])
    # 把过滤幻觉、按段落整理好的可读文本覆盖写回 .txt
    txt_path.write_text((metrics["clean_text"] + "\n") if metrics["clean_text"] else "", encoding="utf-8")

    return {
        "status": "ok",
        "reused": reused,
        "model": model_path.name,
        "srt_path": str(srt_path),
        "txt_path": str(txt_path),
        **{k: v for k, v in metrics.items() if k != "clean_text"},
    }


# ---------------- 2. 画面故事板拆解 ----------------

def pick_timestamps(duration: float, count: int) -> list:
    dur = max(float(duration or 0.0), 1.0)
    if count == 4:
        raw = [0.2, min(2.0, dur * 0.15), dur * 0.5, max(0.3, dur - 0.8)]
    elif count == 9:
        if dur <= 12:
            raw = [dur * (i + 0.3) / 9.3 for i in range(9)]
        else:
            # 黄金前 5 秒加密抽帧（0.2s, 2s, 4s），后段均匀覆盖到收尾
            head = [0.2, 2.0, 4.0]
            tail_start = min(max(6.0, dur * 0.18), dur * 0.45)
            tail_end = max(tail_start + 0.5, dur - 0.6)
            step = (tail_end - tail_start) / 5.0
            raw = head + [tail_start + step * i for i in range(6)]
    else:
        raw = [dur * (i + 0.5) / count for i in range(count)]
    clamped = [round(min(max(0.1, t), max(0.1, dur - 0.15)), 2) for t in raw]
    return clamped


def find_pil_python():
    seen = set()
    candidates = [
        sys.executable,
        shutil.which("python3"),
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        "/usr/bin/python3",
    ]
    for cand in candidates:
        if not cand or cand in seen or not os.path.isfile(cand):
            continue
        seen.add(cand)
        chk = subprocess.run([cand, "-c", "import PIL"], capture_output=True)
        if chk.returncode == 0:
            return cand
    return None


PIL_COMPOSE_HELPER = r'''
import json, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

cfg = json.loads(sys.argv[1])
frames = cfg["frames"]
cols, rows = cfg["cols"], cfg["rows"]
out_path = Path(cfg["out_path"])
title = cfg["title"]
cell_w, cell_h = cfg["cell_w"], cfg["cell_h"]
header_h = 42
pad = 12
gap = 8

font_path = None
for fp in [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/msyh.ttc",
]:
    if Path(fp).is_file():
        font_path = fp
        break

f_title = ImageFont.truetype(font_path, 18) if font_path else ImageFont.load_default()
f_tag = ImageFont.truetype(font_path, 15) if font_path else ImageFont.load_default()

W = pad * 2 + cols * cell_w + (cols - 1) * gap
H = pad * 2 + header_h + rows * cell_h + (rows - 1) * gap
canvas = Image.new("RGB", (W, H), (22, 24, 29))
draw = ImageDraw.Draw(canvas)
draw.text((pad, pad + 6), title, fill=(240, 244, 248), font=f_title)

for idx, item in enumerate(frames):
    r, c = divmod(idx, cols)
    x = pad + c * (cell_w + gap)
    y = pad + header_h + r * (cell_h + gap)
    p = Path(item["path"])
    if p.is_file():
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((cell_w, cell_h), Image.Resampling.LANCZOS)
            ox = x + (cell_w - im.width) // 2
            oy = y + (cell_h - im.height) // 2
            canvas.paste(im, (ox, oy))
    label = f"#{idx+1}  {item['ts']:.1f}s"
    draw.rectangle((x + 4, y + 4, x + 106, y + 28), fill=(0, 0, 0))
    draw.text((x + 10, y + 7), label, fill=(255, 224, 92), font=f_tag)

out_path.parent.mkdir(parents=True, exist_ok=True)
canvas.save(out_path, format="JPEG", quality=90)
'''


def build_storyboard(video_path: Path, grid: str = "3x3", force: bool = False) -> dict:
    info = probe_video(video_path)
    cols, rows = (4, 1) if grid == "4x1" else (3, 3)
    count = cols * rows
    out_path = video_path.with_name(f"{video_path.stem}_storyboard_{grid}.jpg")
    if out_path.is_file() and not force:
        return {"status": "ok", "reused": True, "grid": grid, "path": str(out_path)}

    timestamps = pick_timestamps(info["duration"], count)
    w, h = info["width"] or 720, info["height"] or 1280
    is_landscape = w > h
    cell_w, cell_h = (480, 270) if is_landscape else (270, 480)

    with tempfile.TemporaryDirectory(prefix="md_frames_") as td:
        frame_items = []
        for idx, ts in enumerate(timestamps):
            fp = Path(td) / f"f_{idx:02d}.jpg"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-ss", f"{ts:.2f}", "-i", str(video_path),
                    "-frames:v", "1", "-q:v", "3", str(fp),
                ],
                capture_output=True, timeout=30,
            )
            frame_items.append({"ts": ts, "path": str(fp)})

        pil_py = find_pil_python()
        if pil_py:
            cfg = {
                "frames": frame_items,
                "cols": cols,
                "rows": rows,
                "cell_w": cell_w,
                "cell_h": cell_h,
                "out_path": str(out_path),
                "title": f"{video_path.stem[:42]}  |  {fmt_mmss(info['duration'])}  |  {w}x{h}  ({grid})",
            }
            r = subprocess.run([pil_py, "-c", PIL_COMPOSE_HELPER, json.dumps(cfg, ensure_ascii=False)],
                               capture_output=True, text=True, timeout=60)
            if r.returncode == 0 and out_path.is_file():
                return {
                    "status": "ok",
                    "reused": False,
                    "grid": grid,
                    "timestamps": timestamps,
                    "path": str(out_path),
                }

        # 纯 ffmpeg 兜底拼图
        r_ff = subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-pattern_type", "glob", "-i", f"{td}/f_*.jpg",
                "-vf", f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,"
                       f"pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2:color=0x16181d,tile={cols}x{rows}",
                "-frames:v", "1", "-q:v", "3", str(out_path),
            ],
            capture_output=True, text=True, timeout=60,
        )
        if r_ff.returncode == 0 and out_path.is_file():
            return {
                "status": "ok",
                "reused": False,
                "grid": grid,
                "timestamps": timestamps,
                "path": str(out_path),
                "engine": "ffmpeg_tile_fallback",
            }
        return {"status": "error", "reason": f"抽帧拼图失败：{r_ff.stderr[:200]}"}


# ---------------- 3. 写入 Obsidian 知识库 ----------------

def sanitize_filename(name: str, limit: int = 48) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t#]+', " ", name or "").strip()
    s = re.sub(r"\s+", "-", s)
    return s[:limit].strip("-") or "未命名视频"


def yaml_quote(val: str) -> str:
    clean = re.sub(r"[\r\n]+", " ", str(val or "")).strip()
    escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def write_to_vault(
    video_path: Path,
    meta: dict,
    transcript: dict,
    storyboard: dict,
    vault_dir: Path = DEFAULT_VAULT_INBOX,
    domain: str = "",
    force: bool = False,
) -> dict:
    vault_dir = Path(vault_dir).expanduser().resolve()
    vault_dir.mkdir(parents=True, exist_ok=True)

    platform_raw = (meta.get("platform") or "").lower()
    source_cn = {"douyin": "抖音", "xiaohongshu": "小红书"}.get(platform_raw, "本地视频")
    author = (meta.get("author") or "").strip()
    title = (meta.get("title") or video_path.stem).strip()
    item_id = (meta.get("id") or meta.get("note_id") or "").strip()
    source_url = (meta.get("source_url") or "").strip()
    today = datetime.now(TZ_SH).strftime("%Y-%m-%d")

    info = probe_video(video_path)
    metrics = meta.get("metrics") or {}

    parts = [source_cn]
    if author:
        parts.append(sanitize_filename(author, 16))
    parts.append(sanitize_filename(title, 36))
    if item_id:
        parts.append(item_id[-10:])
    fname = "-".join(p for p in parts if p) + ".md"
    target = vault_dir / fname
    if target.exists() and not force:
        return {"status": "exists", "path": str(target)}

    domain_val = (domain or "").strip()
    fm_lines = [
        "---",
        f"来源: {source_cn}",
        f"作者: {yaml_quote(author)}",
        f"来源链接: {yaml_quote(source_url)}",
        f"收录日期: {today}",
        "资产类型: 原始资料",
        f"领域: {yaml_quote(domain_val)}" if domain_val else '领域: ""',
        "状态: 原始",
        "置信度: 低",
        "实践状态: 未实践",
        "摄入状态: 待处理",
        "---",
    ]

    txt_body = ""
    if transcript and transcript.get("txt_path") and Path(transcript["txt_path"]).is_file():
        txt_body = Path(transcript["txt_path"]).read_text(encoding="utf-8", errors="ignore").strip()

    stat_bits = []
    for k, label in [("likes", "赞"), ("saves", "藏"), ("comments", "评"), ("shares", "转")]:
        if metrics.get(k) is not None:
            stat_bits.append(f"{label} {metrics[k]}")

    lines = fm_lines + [
        "",
        f"# {title}",
        "",
        "## 来源说明",
        "",
        f"- 原始载体：{source_cn}视频（时长 {fmt_mmss(info['duration'])}，{classify_duration_band(info['duration'])}，{info['width']}x{info['height']}）",
        f"- 作品 ID：{item_id or '本地视频'}",
        f"- 作者：{author or '待补'}",
        f"- 原帖链接：{source_url or '待补'}",
    ]
    if stat_bits:
        lines.append(f"- 互动数据：{' / '.join(stat_bits)}")
    lines.append(f"- 获取方式：`baize-media-download`（通道：{meta.get('download_channel') or 'local'}）+ Whisper 本地转写（{transcript.get('model') or '未转写'}）")
    lines.append(f"- 本地文件：`{video_path}`")
    if storyboard and storyboard.get("path"):
        lines.append(f"- 画面故事板：`{storyboard['path']}`")
    if transcript and transcript.get("status") == "ok":
        lines.append(
            f"- 实测语速：{transcript.get('chars_per_min', 0)} 字/分（{transcript.get('char_count', 0)} 字，{transcript.get('pacing_band', '')}）"
        )
    lines.append(f"- 是否完整：{'完整转写' if txt_body else '待补转写'}")

    if meta.get("desc"):
        lines += [
            "",
            "## 原帖正文 / 描述",
            "",
            meta["desc"].strip(),
        ]

    if transcript and transcript.get("status") == "ok":
        lines += [
            "",
            "## 开头与收尾速览（Whisper 自动提取）",
            "",
            f"- **前 5 秒**：{transcript.get('first_5s') or '（无语音）'}",
            f"- **前 15 秒**：{transcript.get('first_15s') or '（无语音）'}",
            f"- **结尾 12 秒**：{transcript.get('last_12s') or '（无语音）'}",
        ]

    lines += [
        "",
        "## 原始内容（Whisper 语音转写）",
        "",
        "> 原始内容永不覆盖；AI 提炼、判断与画面拆解一律写在下方「处理备注」。",
        "",
        txt_body or "（本次未生成口播文本，可能为纯画面/纯音乐视频或跳过了转写。）",
        "",
        "## 处理备注（AI 拆解吸收区）",
        "",
        "- 已确认事实：",
        "- 核心方法 / 可复用步骤：",
        "- 画面与节奏借鉴点（结合故事板）：",
        "- 待核验：",
        "- 可能的派生方向（知识卡 / 选题 / 封面参考）：",
    ]
    if OPTIONAL_VAULT_FOOTER:
        lines += ["", "---", "", OPTIONAL_VAULT_FOOTER]

    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"status": "ok", "path": str(target)}


# ---------------- 统一入口 ----------------

def process_video(
    video_path: Path,
    transcribe: bool = False,
    frames: bool = False,
    grid: str = "3x3",
    to_vault: bool = False,
    vault_dir: Path = DEFAULT_VAULT_INBOX,
    vault_domain: str = "",
    whisper_model: str = None,
    language: str = "zh",
    meta: dict = None,
    force: bool = False,
) -> dict:
    vp = Path(video_path).expanduser().resolve()
    if not vp.is_file():
        return {"status": "error", "reason": f"视频不存在：{vp}"}

    merged_meta = load_sidecar_meta(vp)
    if meta:
        merged_meta.update({k: v for k, v in meta.items() if v not in (None, "")})

    info = probe_video(vp)
    res = {
        "video": str(vp),
        "duration_sec": round(info["duration"], 2),
        "duration": fmt_mmss(info["duration"]),
        "duration_band": classify_duration_band(info["duration"]),
        "resolution": f"{info['width']}x{info['height']}" if info["width"] else "",
        "size_mb": info["size_mb"],
    }

    t_res = {}
    if transcribe:
        print(f"🎙  Whisper 转写中：{vp.name} …", file=sys.stderr)
        t_res = transcribe_video(vp, model=whisper_model, language=language, force=force)
        res["transcript"] = t_res

    s_res = {}
    if frames:
        print(f"🎞  抽帧生成 {grid} 故事板：{vp.name} …", file=sys.stderr)
        s_res = build_storyboard(vp, grid=grid, force=force)
        res["storyboard"] = s_res

    # 保存综合分析 JSON
    if transcribe or frames:
        analysis_path = vp.with_suffix(".analysis.json")
        analysis_path.write_text(json.dumps({**res, "meta": merged_meta}, ensure_ascii=False, indent=2), encoding="utf-8")
        res["analysis_json"] = str(analysis_path)

    if to_vault:
        v_res = write_to_vault(
            vp, merged_meta, t_res, s_res,
            vault_dir=vault_dir, domain=vault_domain, force=force,
        )
        res["vault"] = v_res
        if v_res.get("status") in ("ok", "exists"):
            print(f"📚 知识库落盘（{v_res['status']}）：{v_res['path']}", file=sys.stderr)

    return res


def main():
    ap = argparse.ArgumentParser(description="视频后处理：Whisper 转写 / 抽帧故事板 / Obsidian 落库")
    ap.add_argument("videos", nargs="+", help="本地视频文件路径")
    ap.add_argument("--transcribe", "-t", action="store_true", help="使用本地 Whisper 转文字")
    ap.add_argument("--frames", "-f", action="store_true", help="生成画面拆解故事板")
    ap.add_argument("--grid", choices=["3x3", "4x1"], default="3x3", help="故事板格数（默认 3x3）")
    ap.add_argument("--to-vault", action="store_true", help="将转写与元数据落盘为 Obsidian Markdown 笔记")
    ap.add_argument("--vault-dir", default=str(DEFAULT_VAULT_INBOX), help="自定义知识库落盘目录（也可用环境变量 MEDIA_DOWNLOAD_VAULT_DIR）")
    ap.add_argument("--vault-domain", default="", help="可选主领域标签（如 AI / 内容创作 / 效率工具 等任意文本）")
    ap.add_argument("--whisper-model", default=None, help="模型路径或简写（large/medium/small）")
    ap.add_argument("--language", default="zh", help="转写语言（默认 zh）")
    ap.add_argument("--force", action="store_true", help="强制覆盖已有转写/故事板/笔记")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    out = []
    for v in args.videos:
        out.append(
            process_video(
                Path(v),
                transcribe=args.transcribe,
                frames=args.frames,
                grid=args.grid,
                to_vault=args.to_vault,
                vault_dir=Path(args.vault_dir),
                vault_domain=args.vault_domain,
                whisper_model=args.whisper_model,
                language=args.language,
                force=args.force,
            )
        )
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for item in out:
            print(f"✅ {os.path.basename(item.get('video', ''))} ({item.get('duration', '')}, {item.get('resolution', '')})")
            tr = item.get("transcript") or {}
            if tr.get("status") == "ok":
                print(f"   📝 转写：{tr['txt_path']}（{tr.get('char_count', 0)} 字，{tr.get('chars_per_min', 0)} 字/分）")
            elif tr:
                print(f"   ⚠ 转写：{tr.get('reason')}")
            sb = item.get("storyboard") or {}
            if sb.get("status") == "ok":
                print(f"   🎞 故事板：{sb['path']}")
            vb = item.get("vault") or {}
            if vb.get("path"):
                print(f"   📚 知识库：{vb['path']}（{vb['status']}）")


if __name__ == "__main__":
    main()

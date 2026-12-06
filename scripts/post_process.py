#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations
"""
媒体后处理引擎（自包含于 scripts/）：
1. Whisper 本地语音转文字（双引擎自动降级：whisper-cli 优先 → faster-whisper 跨平台兜底 → openai-whisper）
   输出 .txt / .srt / .analysis.json（含实测语速、前5秒、前15秒、结尾12秒钩子）
2. 自适应横竖屏画面抽帧故事板（3x3 九宫格 / 4x1 四帧快查）
   自动调用带 Pillow 的本机或 skill .venv Python 绘时间戳标题，无 Pillow 时自动降级纯 ffmpeg tile 拼图
3. Obsidian / 本地知识库标准化落盘 + 自动自建目录 + 自动维护索引（kb.py）
   生成含 YAML Frontmatter、来源数据、开头收尾速览、原始转写与 AI 处理备注骨架的 .md 笔记，并立即刷新全库索引

可独立运行，也由 dl.py 在下载后自动调用：
    python3 post_process.py <video.mp4> --transcribe --frames --to-vault
"""

import argparse
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import env_utils  # noqa: E402
import kb  # noqa: E402

env_utils.enrich_path()

TZ_SH = timezone(timedelta(hours=8))
DEFAULT_WHISPER_MODEL = env_utils.DEFAULT_WHISPER_MODELS_DIR / "ggml-large-v3-turbo-q5_0.bin"
DEFAULT_VAULT_ROOT, DEFAULT_VAULT_INBOX = env_utils.resolve_vault_paths()

# 可选自定义页脚：通过环境变量 MEDIA_DOWNLOAD_VAULT_FOOTER 注入，默认留空
OPTIONAL_VAULT_FOOTER = (os.environ.get("MEDIA_DOWNLOAD_VAULT_FOOTER") or "").strip()


# ---------------- 基础探测 ----------------

def probe_video(video_path: Path) -> dict:
    ffprobe = env_utils.find_bin("ffprobe") or "ffprobe"
    try:
        r = subprocess.run(
            [
                ffprobe, "-v", "error",
                "-show_entries", "stream=codec_type,width,height,bit_rate",
                "-show_entries", "format=duration,size",
                "-of", "json", str(video_path),
            ],
            capture_output=True, text=True, timeout=30,
        )
    except FileNotFoundError:
        return {"duration": 0.0, "width": 0, "height": 0, "has_audio": False, "size_mb": 0.0}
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


# ---------------- 1. Whisper 自动转写（多引擎跨平台） ----------------

def find_whisper_model(explicit: str | None = None) -> Path | None:
    return env_utils.find_whisper_model(explicit)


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


FASTER_WHISPER_HELPER = r'''
import json, os, sys
from pathlib import Path
from faster_whisper import WhisperModel

cfg = json.loads(sys.argv[1])
wav_path = cfg["wav_path"]
srt_path = Path(cfg["srt_path"])
model_name = cfg["model_name"]
language = cfg["language"]
prompt = cfg.get("prompt") or ""

def fmt_ts(sec):
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

model = WhisperModel(model_name, device="auto", compute_type="int8")
segments, _info = model.transcribe(
    wav_path,
    language=language or None,
    initial_prompt=prompt or None,
    vad_filter=True,
)
lines = []
for idx, seg in enumerate(segments, 1):
    txt = (seg.text or "").strip()
    if not txt:
        continue
    lines.append(f"{idx}\n{fmt_ts(seg.start)} --> {fmt_ts(seg.end)}\n{txt}\n")
srt_path.write_text("\n".join(lines), encoding="utf-8")
'''


def _run_faster_whisper(
    fw_py: str,
    wav_path: Path,
    srt_path: Path,
    model_choice: str | None,
    language: str,
    prompt: str,
) -> tuple[bool, str, str]:
    short_map = {
        "large": "large-v3-turbo",
        "turbo": "large-v3-turbo",
        "medium": "medium",
        "small": "small",
    }
    m_name = short_map.get((model_choice or "small").lower(), model_choice or "small")
    cfg = {
        "wav_path": str(wav_path),
        "srt_path": str(srt_path),
        "model_name": m_name,
        "language": language,
        "prompt": prompt,
    }
    # 若未指定 HF_ENDPOINT，先试默认源，失败自动切国内 hf-mirror
    env_candidates = [dict(os.environ)]
    if not os.environ.get("HF_ENDPOINT"):
        e2 = dict(os.environ)
        e2["HF_ENDPOINT"] = "https://hf-mirror.com"
        env_candidates.append(e2)

    last_err = ""
    for env_cur in env_candidates:
        r = subprocess.run(
            [fw_py, "-c", FASTER_WHISPER_HELPER, json.dumps(cfg, ensure_ascii=False)],
            capture_output=True, text=True, env=env_cur, timeout=900,
        )
        if r.returncode == 0 and srt_path.is_file():
            return True, f"faster-whisper:{m_name}", ""
        last_err = (r.stderr or r.stdout or "faster-whisper 执行失败")[:240]
    return False, f"faster-whisper:{m_name}", last_err


def transcribe_video(
    video_path: Path,
    model: str | None = None,
    language: str = "zh",
    prompt: str = "以下是一段简体中文短视频口播或教程内容，请使用简体中文标点输出。",
    force: bool = False,
) -> dict:
    ffmpeg = env_utils.find_bin("ffmpeg")
    if not ffmpeg:
        return {
            "status": "unavailable",
            "reason": "未找到 ffmpeg（音轨提取必需）",
            "fix": "运行 ./setup.sh --all 或 python3 scripts/bootstrap.py --all 一键安装依赖",
        }

    whisper_bin = env_utils.find_whisper_cli()
    model_path = find_whisper_model(model)
    fw_py = None if (whisper_bin and model_path) else env_utils.find_python_with_module("faster_whisper")
    oai_whisper = None if ((whisper_bin and model_path) or fw_py) else env_utils.find_bin("whisper")

    if not ((whisper_bin and model_path) or fw_py or oai_whisper):
        return {
            "status": "unavailable",
            "reason": f"本地 Whisper 转写尚未就绪（缺少 whisper-cli/模型 或 faster-whisper）",
            "fix": "运行 ./setup.sh --with-whisper 或 python3 scripts/bootstrap.py --with-whisper 一键安装与下载离线模型",
        }

    info = probe_video(video_path)
    if not info.get("has_audio"):
        return {"status": "no_audio", "reason": "视频不含音轨"}

    prefix = video_path.with_suffix("")
    srt_path = Path(f"{prefix}.srt")
    txt_path = Path(f"{prefix}.txt")

    reused = False
    used_model_label = model_path.name if model_path else (f"faster-whisper:{model or 'small'}" if fw_py else "openai-whisper")

    if srt_path.is_file() and txt_path.is_file() and not force:
        reused = True
    else:
        with tempfile.TemporaryDirectory(prefix="md_wav_") as td:
            wav_path = Path(td) / "audio.wav"
            r_wav = subprocess.run(
                [
                    ffmpeg, "-y", "-v", "error", "-i", str(video_path),
                    "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path),
                ],
                capture_output=True, text=True, timeout=180,
            )
            if r_wav.returncode != 0 or not wav_path.is_file():
                return {"status": "error", "reason": f"提取音轨失败：{r_wav.stderr[:200]}"}

            if whisper_bin and model_path:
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
                used_model_label = model_path.name
            elif fw_py:
                ok_fw, used_model_label, err_fw = _run_faster_whisper(
                    fw_py, wav_path, srt_path, model, language, prompt
                )
                if not ok_fw:
                    return {"status": "error", "reason": f"faster-whisper 失败：{err_fw}"}
            elif oai_whisper:
                oai_model = {"large": "turbo", "turbo": "turbo", "medium": "medium", "small": "small"}.get(
                    (model or "small").lower(), "small"
                )
                r_oai = subprocess.run(
                    [
                        oai_whisper, str(wav_path), "--model", oai_model,
                        "--language", language, "--output_format", "srt",
                        "--output_dir", td,
                    ],
                    capture_output=True, text=True, timeout=900,
                )
                gen_srt = Path(td) / "audio.srt"
                if r_oai.returncode != 0 or not gen_srt.is_file():
                    return {"status": "error", "reason": f"openai-whisper 失败：{r_oai.stderr[:240]}"}
                srt_path.write_text(gen_srt.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")
                used_model_label = f"openai-whisper:{oai_model}"

    srt_text = srt_path.read_text(encoding="utf-8", errors="ignore")
    metrics = parse_srt_metrics(srt_text, info["duration"])
    txt_path.write_text((metrics["clean_text"] + "\n") if metrics["clean_text"] else "", encoding="utf-8")

    return {
        "status": "ok",
        "reused": reused,
        "model": used_model_label,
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
            head = [0.2, 2.0, 4.0]
            tail_start = min(max(6.0, dur * 0.18), dur * 0.45)
            tail_end = max(tail_start + 0.5, dur - 0.6)
            step = (tail_end - tail_start) / 5.0
            raw = head + [tail_start + step * i for i in range(6)]
    else:
        raw = [dur * (i + 0.5) / count for i in range(count)]
    return [round(min(max(0.1, t), max(0.1, dur - 0.15)), 2) for t in raw]


def find_pil_python() -> str | None:
    return env_utils.find_python_with_module("PIL")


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
    ffmpeg = env_utils.find_bin("ffmpeg")
    if not ffmpeg:
        return {"status": "unavailable", "reason": "未找到 ffmpeg，无法抽取故事板"}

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
                    ffmpeg, "-y", "-v", "error",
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

        # 纯 ffmpeg 兜底拼图（用序列号 %02d 兼容 Windows，避免 -pattern_type glob 在 Windows 失效）
        r_ff = subprocess.run(
            [
                ffmpeg, "-y", "-v", "error",
                "-i", os.path.join(td, "f_%02d.jpg"),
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


# ---------------- 3. 写入知识库并自动维护索引 ----------------

def sanitize_filename(name: str, limit: int = 48) -> str:
    return kb.sanitize_filename(name, limit)


def yaml_quote(val: str) -> str:
    return kb.yaml_quote(val)


def write_to_vault(
    video_path: Path,
    meta: dict,
    transcript: dict,
    storyboard: dict,
    vault_dir: Path | str | None = None,
    vault_root: Path | str | None = None,
    domain: str = "",
    tags: list[str] | str | None = None,
    summary: str = "",
    force: bool = False,
    auto_reindex: bool = True,
) -> dict:
    resolved_root, resolved_inbox = env_utils.resolve_vault_paths(vault_root, vault_dir)
    # 小白电脑没有目录或知识库时，自动无痛自建知识库结构与初始索引
    kb.ensure_vault_initialized(resolved_root, resolved_inbox)

    platform_raw = (meta.get("platform") or "").lower()
    source_cn = {
        "douyin": "抖音",
        "xiaohongshu": "小红书",
        "bilibili": "B站",
        "youtube": "YouTube",
    }.get(platform_raw, "本地视频")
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
    target = resolved_inbox / fname
    if target.exists() and not force:
        idx_res = kb.rebuild_indexes(resolved_root, resolved_inbox) if auto_reindex else None
        return {
            "status": "exists",
            "path": str(target),
            "vault_root": str(resolved_root),
            "index": idx_res,
        }

    domain_val = (domain or "").strip()
    tag_list = kb.parse_tags_input(tags)
    tag_yaml = "[" + ", ".join(yaml_quote(t) for t in tag_list) + "]" if tag_list else "[]"

    txt_body = ""
    if transcript and transcript.get("txt_path") and Path(transcript["txt_path"]).is_file():
        txt_body = Path(transcript["txt_path"]).read_text(encoding="utf-8", errors="ignore").strip()

    auto_summary = (summary or "").strip()
    if not auto_summary and transcript and transcript.get("first_5s"):
        auto_summary = transcript["first_5s"][:100]

    fm_lines = [
        "---",
        f"来源: {source_cn}",
        f"作者: {yaml_quote(author)}",
        f"作品ID: {yaml_quote(item_id)}",
        f"来源链接: {yaml_quote(source_url)}",
        f"收录日期: {today}",
        "资产类型: 原始资料",
        f"领域: {yaml_quote(domain_val)}" if domain_val else '领域: ""',
        f"标签: {tag_yaml}",
        f"一句话结论: {yaml_quote(auto_summary)}",
        "状态: 原始",
        "置信度: 低",
        "实践状态: 未实践",
        "摄入状态: 待处理",
        "---",
    ]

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

    if txt_body:
        completeness = "完整转写"
        body_placeholder = txt_body
    elif transcript and transcript.get("status") == "unavailable":
        completeness = f"待补转写（{transcript.get('reason', '未配置 Whisper')}）"
        body_placeholder = f"（本地 Whisper 尚未就绪，未生成口播文本。请运行 `{transcript.get('fix') or './setup.sh --with-whisper'}` 后，用 `--force` 补跑转写。）"
    elif transcript and transcript.get("status") == "no_audio":
        completeness = "无音轨（纯画面视频）"
        body_placeholder = "（该视频不含音轨，请结合画面故事板提取屏显文字。）"
    else:
        completeness = "待补转写"
        body_placeholder = "（本次未生成口播文本，可能为纯画面/纯音乐视频或跳过了转写。）"
    lines.append(f"- 是否完整：{completeness}")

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
        body_placeholder,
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

    idx_res = kb.rebuild_indexes(resolved_root, resolved_inbox) if auto_reindex else None
    return {
        "status": "ok",
        "path": str(target),
        "vault_root": str(resolved_root),
        "wikilink": target.relative_to(resolved_root).as_posix()[:-3],
        "index": idx_res,
    }


# ---------------- 统一入口 ----------------

def process_video(
    video_path: Path,
    transcribe: bool = False,
    frames: bool = False,
    grid: str = "3x3",
    to_vault: bool = False,
    vault_dir: Path | str | None = None,
    vault_root: Path | str | None = None,
    vault_domain: str = "",
    vault_tags: list[str] | str | None = None,
    vault_summary: str = "",
    whisper_model: str | None = None,
    language: str = "zh",
    meta: dict | None = None,
    force: bool = False,
    auto_reindex: bool = True,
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
    elif to_vault:
        # 单独执行 --to-vault 时，自动复用同目录已生成的转写产物；若尚无转写则自动补跑
        prefix = vp.with_suffix("")
        existing_srt = Path(f"{prefix}.srt")
        existing_txt = Path(f"{prefix}.txt")
        existing_analysis = vp.with_suffix(".analysis.json")
        if existing_analysis.is_file():
            try:
                prev = json.loads(existing_analysis.read_text(encoding="utf-8"))
                if isinstance(prev.get("transcript"), dict) and prev["transcript"].get("status") == "ok":
                    t_res = prev["transcript"]
            except (OSError, ValueError):
                pass
        if not t_res and existing_srt.is_file():
            metrics = parse_srt_metrics(existing_srt.read_text(encoding="utf-8", errors="ignore"), info["duration"])
            if not existing_txt.is_file() and metrics["clean_text"]:
                existing_txt.write_text(metrics["clean_text"] + "\n", encoding="utf-8")
            t_res = {
                "status": "ok",
                "reused": True,
                "model": "cached",
                "srt_path": str(existing_srt),
                "txt_path": str(existing_txt),
                **{k: v for k, v in metrics.items() if k != "clean_text"},
            }
        elif not t_res and existing_txt.is_file() and existing_txt.stat().st_size > 0:
            t_res = {"status": "ok", "reused": True, "model": "cached", "txt_path": str(existing_txt)}
        elif not t_res:
            print(f"🎙  Whisper 转写中：{vp.name} …", file=sys.stderr)
            t_res = transcribe_video(vp, model=whisper_model, language=language, force=force)
        if t_res:
            res["transcript"] = t_res

    s_res = {}
    if frames:
        print(f"🎞  抽帧生成 {grid} 故事板：{vp.name} …", file=sys.stderr)
        s_res = build_storyboard(vp, grid=grid, force=force)
        res["storyboard"] = s_res
    elif to_vault:
        for cand_grid in (grid, "3x3", "4x1"):
            cand_sb = vp.with_name(f"{vp.stem}_storyboard_{cand_grid}.jpg")
            if cand_sb.is_file():
                s_res = {"status": "ok", "reused": True, "grid": cand_grid, "path": str(cand_sb)}
                res["storyboard"] = s_res
                break

    if transcribe or frames:
        analysis_path = vp.with_suffix(".analysis.json")
        analysis_path.write_text(json.dumps({**res, "meta": merged_meta}, ensure_ascii=False, indent=2), encoding="utf-8")
        res["analysis_json"] = str(analysis_path)

    if to_vault:
        v_res = write_to_vault(
            vp, merged_meta, t_res, s_res,
            vault_dir=vault_dir, vault_root=vault_root,
            domain=vault_domain, tags=vault_tags, summary=vault_summary,
            force=force, auto_reindex=auto_reindex,
        )
        res["vault"] = v_res
        if v_res.get("status") in ("ok", "exists"):
            print(f"📚 知识库落盘（{v_res['status']}）：{v_res['path']}", file=sys.stderr)
            if v_res.get("index"):
                cnt = v_res["index"].get("counts") or {}
                print(
                    f"🗂  索引已自动刷新：知识卡 {cnt.get('cards', 0)} 张 · 原始资料 {cnt.get('inbox', 0)} 篇",
                    file=sys.stderr,
                )

    return res


def main():
    ap = argparse.ArgumentParser(description="视频后处理：Whisper 转写 / 抽帧故事板 / 知识库落盘与自动索引")
    ap.add_argument("videos", nargs="+", help="本地视频文件路径")
    ap.add_argument("--transcribe", "-t", action="store_true", help="使用本地 Whisper 转文字")
    ap.add_argument("--frames", "-f", action="store_true", help="生成画面拆解故事板")
    ap.add_argument("--grid", choices=["3x3", "4x1"], default="3x3", help="故事板格数（默认 3x3）")
    ap.add_argument("--to-vault", action="store_true", help="落盘为 Markdown 知识库笔记并自动更新索引")
    ap.add_argument("--vault-root", default=None, help="知识库根目录（默认自动探测或 ~/Documents/Obsidian Vault）")
    ap.add_argument("--vault-dir", default=None, help="自定义收件箱目录（覆盖默认 01-收件箱）")
    ap.add_argument("--vault-domain", default="", help="可选主领域标签（如 AI / 内容创作 / 效率工具）")
    ap.add_argument("--tags", default="", help="可选标签（逗号分隔，如 AI,工作流,Obsidian）")
    ap.add_argument("--summary", default="", help="可选一句话核心结论")
    ap.add_argument("--no-reindex", action="store_true", help="写入后暂不自动重建索引")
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
                vault_dir=args.vault_dir,
                vault_root=args.vault_root,
                vault_domain=args.vault_domain,
                vault_tags=args.tags,
                vault_summary=args.summary,
                whisper_model=args.whisper_model,
                language=args.language,
                force=args.force,
                auto_reindex=not args.no_reindex,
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
                if tr.get("fix"):
                    print(f"      → {tr['fix']}")
            sb = item.get("storyboard") or {}
            if sb.get("status") == "ok":
                print(f"   🎞 故事板：{sb['path']}")
            vb = item.get("vault") or {}
            if vb.get("path"):
                print(f"   📚 知识库：{vb['path']}（{vb['status']}）")


if __name__ == "__main__":
    main()

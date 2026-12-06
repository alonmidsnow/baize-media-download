#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations
"""
本地知识库自建、自动索引与毫秒级检索模块（零第三方依赖，兼容 Obsidian 与任意本地目录）。

核心能力：
1. init         自动检测/自建开箱即用的 Markdown / Obsidian 知识库目录与总索引（绝不覆盖用户已有总索引与规则）
2. reindex      扫描全库笔记，自动更新 01-收件箱/_索引.md、02-知识卡/_索引.md、知识库总索引.md 与 .baize-kb-index.json
3. card         从视频原始资料提炼创建结构化「知识卡」，自动建立双向链接并刷新索引
4. update-note  安全更新收件箱笔记的 Frontmatter（领域/标签/一句话结论）与「AI 拆解吸收区」，永不覆盖原始转写
5. search       基于索引对标题/标签/领域/摘要/转写全文做加权检索，快速定位已有知识
6. stats / list 快速查看知识库资产概览与最近收录

示例：
    python3 scripts/kb.py init
    python3 scripts/kb.py reindex
    python3 scripts/kb.py search "Whisper 幻觉"
    python3 scripts/kb.py card --title "AI知识库四步法" --domain "AI" --summary "采集→转写→成卡→建索引"
"""

import argparse
from collections import defaultdict
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import env_utils  # noqa: E402

TZ_SH = timezone(timedelta(hours=8))
INDEX_START = "<!-- BAIZE_KB_INDEX_START -->"
INDEX_END = "<!-- BAIZE_KB_INDEX_END -->"
JSON_INDEX_NAME = ".baize-kb-index.json"

SKIP_DIRS = {
    ".obsidian", ".git", ".trash", ".workbuddy", ".trae", ".tmp_ima_export",
    "node_modules", ".venv", "venv", "__pycache__",
    "99-归档", "99-暂存", "私域-个人蒸馏", "docs", "00-系统",
}
INDEX_FILENAMES = {
    "_索引.md", "_视频资料索引.md", "知识库总索引.md",
    "Home.md", "AGENTS.md", "CLAUDE.md", "README.md", "README-使用指南.md",
}


# ---------------- 工具函数 ----------------

def now_str() -> str:
    return datetime.now(TZ_SH).strftime("%Y-%m-%d %H:%M")


def today_str() -> str:
    return datetime.now(TZ_SH).strftime("%Y-%m-%d")


def sanitize_filename(name: str, limit: int = 48) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t#]+', " ", name or "").strip()
    s = re.sub(r"\s+", "-", s)
    return s[:limit].strip("-") or "未命名"


def yaml_quote(val: str) -> str:
    clean = re.sub(r"[\r\n]+", " ", str(val or "")).strip()
    escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def parse_tags_input(raw: str | list[str] | None) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        items = raw
    else:
        items = re.split(r"[,，、;；\s]+", str(raw))
    out = []
    seen = set()
    for it in items:
        t = str(it).strip().lstrip("#").strip("\"'[]")
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def md_escape_cell(text: str, limit: int = 80) -> str:
    s = re.sub(r"[\r\n]+", " ", str(text or "")).strip()
    s = s.replace("|", "\\|")
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s or "—"


def has_managed_markers(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        txt = path.read_text(encoding="utf-8", errors="ignore")
        return INDEX_START in txt and INDEX_END in txt
    except OSError:
        return False


def replace_managed_block(path: Path, header_template: str, block_body: str, footer_template: str = "") -> str:
    """
    安全更新托管区块：
    - 文件不存在：写入 header + markers + body + footer
    - 文件存在且包含 markers：只替换 markers 内部，100% 保留用户的手动内容
    - 返回写入状态：'created' | 'updated' | 'skipped_custom'
    """
    managed = f"{INDEX_START}\n{block_body.rstrip()}\n{INDEX_END}"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        content = header_template.rstrip() + "\n\n" + managed + ("\n\n" + footer_template.strip() if footer_template.strip() else "") + "\n"
        path.write_text(content, encoding="utf-8")
        return "created"

    existing = path.read_text(encoding="utf-8", errors="ignore")
    if INDEX_START in existing and INDEX_END in existing:
        pattern = re.compile(re.escape(INDEX_START) + r".*?" + re.escape(INDEX_END), re.DOTALL)
        updated = pattern.sub(lambda _m: managed, existing, count=1)
        path.write_text(updated, encoding="utf-8")
        return "updated"

    return "skipped_custom"


# ---------------- Vault 结构探测与自建 ----------------

def detect_vault_layout(vault_root: Path, inbox_dir: Path | None = None) -> dict:
    """
    探测目标目录是：
    - multi_domain：已存在多领域目录（如 02-内容创作/知识卡、03-AI/知识卡）
    - starter：空白目录或标准极简目录（01-收件箱 + 02-知识卡）
    """
    root = Path(vault_root).expanduser().resolve()
    inbox = Path(inbox_dir).expanduser().resolve() if inbox_dir else (root / "01-收件箱")

    domain_card_dirs: dict[str, Path] = {}
    if root.is_dir():
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name in SKIP_DIRS or child.name.startswith("."):
                continue
            cards_sub = child / "知识卡"
            if cards_sub.is_dir():
                # 提取领域名：如 "03-AI" -> "AI"，"02-内容创作" -> "内容创作"
                dom_name = re.sub(r"^\d+[-_.]\s*", "", child.name).strip() or child.name
                domain_card_dirs[dom_name] = cards_sub

    layout = "multi_domain" if domain_card_dirs else "starter"
    master_index = root / "知识库总索引.md"
    inbox_index_primary = inbox / "_索引.md"
    inbox_index_target = (
        inbox_index_primary
        if (not inbox_index_primary.exists() or has_managed_markers(inbox_index_primary))
        else (inbox / "_视频资料索引.md")
    )
    starter_cards_dir = root / "02-知识卡"
    cards_index_primary = starter_cards_dir / "_索引.md"

    return {
        "vault_root": root,
        "inbox_dir": inbox,
        "layout": layout,
        "domain_card_dirs": domain_card_dirs,
        "default_cards_dir": starter_cards_dir,
        "master_index": master_index,
        "master_index_managed": (not master_index.exists()) or has_managed_markers(master_index),
        "inbox_index": inbox_index_target,
        "cards_index": cards_index_primary,
        "json_index": root / JSON_INDEX_NAME,
    }


STARTER_AGENTS_MD = """# 个人视频知识库 · AI Agent 操作说明

本目录由 `baize-media-download` 自动初始化，既可以直接用 **Obsidian** 打开作为 Vault，也可以直接用任意 Markdown 编辑器 / AI Agent 读写。

## 目录分工

- `知识库总索引.md`：全库导航入口（自动维护，保留你在标记区块外的手动编辑）
- `01-收件箱/`：视频原始语音转写与拆解笔记（**原始转写正文永不覆盖**；AI 提炼写在「处理备注」区）
- `02-知识卡/`：从高价值视频中提炼出的结构化、可复用知识卡（按领域与标签自动建索引）
- `.baize-kb-index.json`：自动维护的轻量全文检索索引

## 常用维护原则

1. 写入视频笔记或新建知识卡后，运行 `kb.py reindex` 刷新全部索引。
2. 查找已有知识优先运行 `kb.py search "关键词"`，先命中知识卡，再按 `[[关联原文]]` 回溯原始转写。
3. 不覆盖 `01-收件箱/` 笔记的「原始内容」段落，不在无确认情况下删除已有笔记。
"""


def ensure_vault_initialized(
    vault_root: Path | str | None = None,
    inbox_dir: Path | str | None = None,
    save_to_config: bool = False,
) -> dict:
    """确保知识库根目录、收件箱、知识卡目录和初始索引存在（幂等，绝不覆盖用户现有自定义文件）。"""
    resolved_root, resolved_inbox = env_utils.resolve_vault_paths(vault_root, inbox_dir)
    created_items: list[str] = []

    if not resolved_root.exists():
        resolved_root.mkdir(parents=True, exist_ok=True)
        created_items.append(str(resolved_root))

    if not resolved_inbox.exists():
        resolved_inbox.mkdir(parents=True, exist_ok=True)
        created_items.append(str(resolved_inbox))

    info = detect_vault_layout(resolved_root, resolved_inbox)

    if info["layout"] == "starter":
        if not info["default_cards_dir"].exists():
            info["default_cards_dir"].mkdir(parents=True, exist_ok=True)
            created_items.append(str(info["default_cards_dir"]))
        agents_file = resolved_root / "AGENTS.md"
        if not agents_file.exists():
            agents_file.write_text(STARTER_AGENTS_MD, encoding="utf-8")
            created_items.append(str(agents_file))

    if save_to_config:
        env_utils.save_config({"vault_root": str(resolved_root)})

    idx_res = rebuild_indexes(resolved_root, resolved_inbox)
    return {
        "status": "ok",
        "vault_root": str(resolved_root),
        "inbox_dir": str(resolved_inbox),
        "layout": info["layout"],
        "created": created_items,
        "index": idx_res,
    }


# ---------------- Markdown & Frontmatter 解析 ----------------

def parse_frontmatter(text: str) -> tuple[dict, str]:
    """轻量零依赖 YAML Frontmatter 解析器（支持标量、行内数组、多行列表）。"""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        return {}, text
    end_idx = None
    for i in range(1, min(len(lines), 120)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return {}, text

    fm: dict = {}
    current_list_key = None
    for line in lines[1:end_idx]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if current_list_key and re.match(r"^\s*-\s+", line):
            val = re.sub(r"^\s*-\s+", "", line).strip().strip('"').strip("'")
            if val:
                fm.setdefault(current_list_key, []).append(val)
            continue
        current_list_key = None
        m = re.match(r"^([^:：]+):\s*(.*)$", line)
        if not m:
            continue
        k = m.group(1).strip()
        v = m.group(2).strip()
        # 去掉末尾行内注释（不破坏 URL 里的 // 或引号内内容）
        if v and not (v.startswith('"') or v.startswith("'") or v.startswith("http")):
            v = re.sub(r"\s+#.*$", "", v).strip()
        if v == "":
            fm[k] = []
            current_list_key = k
        elif v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            fm[k] = [it.strip().strip('"').strip("'") for it in re.split(r"[,，]", inner) if it.strip()]
        else:
            fm[k] = v.strip('"').strip("'")

    # 清洗空列表键为空字符串（除标签/tags外）
    for k, v in list(fm.items()):
        if isinstance(v, list) and not v and k not in ("tags", "标签"):
            fm[k] = ""

    body = "\n".join(lines[end_idx + 1 :])
    return fm, body


def extract_section(body: str, heading_pattern: str) -> str:
    m = re.search(rf"^##\s+.*?(?:{heading_pattern}).*$", body, re.MULTILINE)
    if not m:
        return ""
    start = m.end()
    nxt = re.search(r"^##\s+", body[start:], re.MULTILINE)
    chunk = body[start : start + nxt.start()] if nxt else body[start:]
    return chunk.strip()


def infer_domain_from_path(rel_parts: tuple[str, ...]) -> str:
    if not rel_parts:
        return ""
    top = rel_parts[0]
    if top in ("01-收件箱", "02-知识卡"):
        if len(rel_parts) >= 3:
            return rel_parts[1]
        return ""
    m = re.match(r"^\d+[-_.]\s*(.+)$", top)
    return m.group(1).strip() if m else ""


def parse_markdown_note(path: Path, vault_root: Path) -> dict | None:
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    if not raw.strip():
        return None

    rel = path.relative_to(vault_root)
    rel_posix = rel.as_posix()
    fm, body = parse_frontmatter(raw)

    # 标题
    m_h1 = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
    title = m_h1.group(1).strip() if m_h1 else path.stem

    # 资产类型
    asset_type = str(fm.get("资产类型") or "").strip()
    if not asset_type:
        if "知识卡" in rel.parts or "02-知识卡" in rel.parts:
            asset_type = "知识卡"
        elif "01-收件箱" in rel.parts or "原始资料" in rel.parts:
            asset_type = "原始资料"
        else:
            asset_type = "笔记"

    # 领域
    domain = str(fm.get("领域") or "").strip()
    if not domain:
        domain = infer_domain_from_path(rel.parts)

    # 标签
    tags = parse_tags_input(fm.get("标签")) + parse_tags_input(fm.get("tags"))
    tags = list(dict.fromkeys(tags))

    # 日期
    date_val = str(fm.get("收录日期") or fm.get("更新时间") or fm.get("date") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}", date_val):
        try:
            date_val = datetime.fromtimestamp(path.stat().st_mtime, TZ_SH).strftime("%Y-%m-%d")
        except OSError:
            date_val = today_str()
    else:
        date_val = date_val[:10]

    # 摘要 / 一句话结论
    summary = str(fm.get("一句话结论") or fm.get("结论") or fm.get("summary") or "").strip()
    notes_sec = extract_section(body, "处理备注|一句话结论|核心要点|核心方法")
    if not summary and notes_sec:
        for ln in notes_sec.splitlines():
            ln_s = ln.strip()
            if not ln_s or ln_s.startswith(">"):
                continue
            # 跳过空模板项如 "- 已确认事实："
            m_kv = re.match(r"^[-*]\s*([^:：]+)[:：]\s*(.*)$", ln_s)
            if m_kv:
                val = m_kv.group(2).strip()
                if val:
                    summary = val
                    break
            elif not ln_s.startswith("#"):
                summary = re.sub(r"^[-*]\s*", "", ln_s)
                break
    if not summary:
        m_5s = re.search(r"\*\*前\s*5\s*秒\*\*[:：]\s*(.+)", body)
        if m_5s and "无语音" not in m_5s.group(1):
            summary = m_5s.group(1).strip()
    if not summary:
        raw_sec = extract_section(body, "原始内容")
        for ln in (raw_sec or body).splitlines():
            s = ln.strip()
            if s and not s.startswith(("#", ">", "-", "*", "|", "![", "```")) and "本次未生成口播文本" not in s:
                summary = s
                break
    summary = re.sub(r"\s+", " ", summary).strip()[:160]

    trigger = str(fm.get("触发场景") or "").strip()
    if not trigger:
        trig_sec = extract_section(body, "适用场景|触发场景")
        for ln in trig_sec.splitlines():
            s = re.sub(r"^[-*]\s*", "", ln.strip())
            if s and not s.startswith("#"):
                trigger = s[:120]
                break

    source = str(fm.get("来源") or "").strip()
    author = str(fm.get("作者") or "").strip()
    source_url = str(fm.get("来源链接") or "").strip()
    status = str(fm.get("状态") or "").strip()
    ingest_status = str(fm.get("摄入状态") or "").strip()
    source_note = str(fm.get("关联原文") or "").strip()
    if not source_note:
        m_link = re.search(r"\[\[([^\]]+)\]\]", extract_section(body, "来源与原文追溯|来源说明"))
        if m_link:
            source_note = m_link.group(1).split("|")[0].strip()

    # 清洗可检索正文片段（去 markdown 噪音，保留完整高信号内容）
    clean_body = re.sub(r"```.*?```", " ", body, flags=re.DOTALL)
    clean_body = re.sub(r"<!--.*?-->", " ", clean_body, flags=re.DOTALL)
    clean_body = re.sub(r"\s+", " ", clean_body).strip()

    return {
        "rel_path": rel_posix,
        "stem": path.stem,
        "wikilink": rel_posix[:-3] if rel_posix.endswith(".md") else rel_posix,
        "title": title,
        "asset_type": asset_type,
        "domain": domain or "未分类",
        "source": source,
        "author": author,
        "source_url": source_url,
        "date": date_val,
        "status": status,
        "ingest_status": ingest_status,
        "tags": tags,
        "summary": summary,
        "trigger": trigger,
        "source_note": source_note,
        "notes_text": re.sub(r"\s+", " ", notes_sec).strip()[:2000],
        "body_text": clean_body[:12000],
        "mtime": round(path.stat().st_mtime, 2),
    }


def scan_vault_notes(vault_root: Path) -> list[dict]:
    notes: list[dict] = []
    if not vault_root.is_dir():
        return notes
    for dirpath, dirnames, filenames in os.walk(vault_root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS and not d.startswith(".")
        )
        for fn in sorted(filenames):
            if not fn.endswith(".md"):
                continue
            if fn in INDEX_FILENAMES or fn.startswith("_索引"):
                continue
            p = Path(dirpath) / fn
            item = parse_markdown_note(p, vault_root)
            if item:
                notes.append(item)
    notes.sort(key=lambda x: (x["date"], x["mtime"], x["title"]), reverse=True)
    return notes


# ---------------- 自动维护多层索引 ----------------

def format_wikilink(item: dict, use_short_title: bool = True, in_table: bool = False) -> str:
    target = item["wikilink"]
    if use_short_title:
        label = md_escape_cell(item["title"], 44)
        sep = r"\|" if in_table else "|"
        return f"[[{target}{sep}{label}]]"
    return f"[[{target}]]"


def render_inbox_index_block(inbox_notes: list[dict]) -> str:
    lines = [
        f"> 最后自动更新：{now_str()} ｜ 共 **{len(inbox_notes)}** 篇原始资料",
        "",
    ]
    if not inbox_notes:
        lines.append("_暂无收录的视频原始资料。发送抖音/小红书链接并使用 `--to-vault` 后会自动登记在这里。_")
        return "\n".join(lines)

    # 领域统计
    by_dom: dict[str, int] = defaultdict(int)
    for n in inbox_notes:
        by_dom[n["domain"]] += 1
    dom_summary = " · ".join(f"**{d}**（{c}）" for d, c in sorted(by_dom.items(), key=lambda kv: (-kv[1], kv[0])))
    lines.append(f"**领域分布**：{dom_summary}")
    lines.append("")
    lines.append("| 收录日期 | 领域 | 标题（点击直达） | 来源 / 作者 | 摘要 / 开头速览 | 摄入状态 |")
    lines.append("|---|---|---|---|---|---|")
    for n in inbox_notes:
        src_auth = " / ".join(x for x in [n["source"], n["author"]] if x) or "—"
        lines.append(
            f"| {n['date']} | {md_escape_cell(n['domain'], 16)} | {format_wikilink(n, in_table=True)} "
            f"| {md_escape_cell(src_auth, 24)} | {md_escape_cell(n['summary'], 56)} | {md_escape_cell(n['ingest_status'] or n['status'] or '待处理', 12)} |"
        )
    return "\n".join(lines)


def render_cards_index_block(card_notes: list[dict]) -> str:
    lines = [
        f"> 最后自动更新：{now_str()} ｜ 共 **{len(card_notes)}** 张结构化知识卡",
        "",
    ]
    if not card_notes:
        lines.append("_暂无知识卡。可将收件箱中的高价值视频通过 `scripts/kb.py card` 或直接让 AI 提炼为可复用知识卡。_")
        return "\n".join(lines)

    # 一、按领域速查
    by_dom: dict[str, list[dict]] = defaultdict(list)
    for n in card_notes:
        by_dom[n["domain"]].append(n)

    lines.append("## 一、按领域速查")
    lines.append("")
    for dom in sorted(by_dom.keys()):
        items = by_dom[dom]
        lines.append(f"### {dom}（{len(items)}）")
        lines.append("")
        lines.append("| 知识卡 | 一句话结论 | 适用场景 | 日期 |")
        lines.append("|---|---|---|---|")
        for n in items:
            lines.append(
                f"| {format_wikilink(n, in_table=True)} | {md_escape_cell(n['summary'], 54)} "
                f"| {md_escape_cell(n['trigger'], 36)} | {n['date']} |"
            )
        lines.append("")

    # 二、按标签速查
    by_tag: dict[str, list[dict]] = defaultdict(list)
    for n in card_notes:
        for t in n["tags"]:
            by_tag[t].append(n)
    if by_tag:
        lines.append("## 二、按标签速查")
        lines.append("")
        for tag, items in sorted(by_tag.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:40]:
            links = " · ".join(format_wikilink(x) for x in items[:8])
            more = f" 等 {len(items)} 篇" if len(items) > 8 else ""
            lines.append(f"- **#{tag}**（{len(items)}）：{links}{more}")
        lines.append("")

    return "\n".join(lines)


def render_master_index_block(all_notes: list[dict], inbox_notes: list[dict], card_notes: list[dict]) -> str:
    by_dom: dict[str, dict[str, int]] = defaultdict(lambda: {"cards": 0, "inbox": 0, "other": 0})
    tag_counts: dict[str, int] = defaultdict(int)
    for n in all_notes:
        d = n["domain"]
        if n["asset_type"] == "知识卡":
            by_dom[d]["cards"] += 1
        elif n["rel_path"].startswith("01-收件箱/") or n["asset_type"] == "原始资料":
            by_dom[d]["inbox"] += 1
        else:
            by_dom[d]["other"] += 1
        for t in n["tags"]:
            tag_counts[t] += 1

    lines = [
        f"> 最后自动更新：{now_str()} ｜ 知识卡 **{len(card_notes)}** 张 · 原始资料 **{len(inbox_notes)}** 篇 · 全部笔记 **{len(all_notes)}** 篇",
        "",
        "## 一、领域总览",
        "",
        "| 领域 | 知识卡 | 原始资料 | 快捷入口 |",
        "|---|---|---|---|",
    ]
    if by_dom:
        for dom in sorted(by_dom.keys()):
            st = by_dom[dom]
            lines.append(f"| **{dom}** | {st['cards']} | {st['inbox']} | [[02-知识卡/_索引]] · [[01-收件箱/_索引]] |")
    else:
        lines.append("| 暂无数据 | 0 | 0 | 发送视频链接并启用 `--to-vault` 后自动填充 |")

    if tag_counts:
        top_tags = " · ".join(f"`#{t}`({c})" for t, c in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20])
        lines += ["", "## 二、高频标签", "", top_tags]

    lines += ["", "## 三、最新知识卡（快速复用）", ""]
    if card_notes:
        lines += ["| 知识卡 | 领域 | 一句话结论 | 日期 |", "|---|---|---|---|"]
        for n in card_notes[:12]:
            lines.append(
                f"| {format_wikilink(n, in_table=True)} | {md_escape_cell(n['domain'], 14)} | {md_escape_cell(n['summary'], 56)} | {n['date']} |"
            )
    else:
        lines.append("_暂无知识卡。高价值视频入库后，可让 AI 提炼生成结构化知识卡。_")

    lines += ["", "## 四、最新视频原始资料（收件箱）", ""]
    if inbox_notes:
        lines += ["| 标题 | 领域 | 来源 / 作者 | 摘要 | 日期 |", "|---|---|---|---|---|"]
        for n in inbox_notes[:12]:
            src_auth = " / ".join(x for x in [n["source"], n["author"]] if x) or "—"
            lines.append(
                f"| {format_wikilink(n, in_table=True)} | {md_escape_cell(n['domain'], 14)} | {md_escape_cell(src_auth, 20)} "
                f"| {md_escape_cell(n['summary'], 48)} | {n['date']} |"
            )
    else:
        lines.append("_暂无视频原始资料。_")

    return "\n".join(lines)


def rebuild_indexes(vault_root: Path | str | None = None, inbox_dir: Path | str | None = None) -> dict:
    """扫描全库并原子刷新 JSON 检索索引 + Markdown 可视化索引（安全不覆盖自定义文档）。"""
    resolved_root, resolved_inbox = env_utils.resolve_vault_paths(vault_root, inbox_dir)
    resolved_root.mkdir(parents=True, exist_ok=True)
    resolved_inbox.mkdir(parents=True, exist_ok=True)

    info = detect_vault_layout(resolved_root, resolved_inbox)
    all_notes = scan_vault_notes(resolved_root)

    try:
        rel_inbox = resolved_inbox.relative_to(resolved_root).as_posix()
        inbox_rel_prefix = "" if rel_inbox in ("", ".") else (rel_inbox.rstrip("/") + "/")
    except ValueError:
        inbox_rel_prefix = "01-收件箱/"

    if inbox_rel_prefix:
        inbox_notes = [n for n in all_notes if n["rel_path"].startswith(inbox_rel_prefix)]
    else:
        inbox_notes = [n for n in all_notes if "/" not in n["rel_path"] or n["asset_type"] == "原始资料"]
    card_notes = [n for n in all_notes if n["asset_type"] == "知识卡"]

    # 1. 原子写入机器检索索引 .baize-kb-index.json
    domains_map: dict[str, int] = defaultdict(int)
    tags_map: dict[str, int] = defaultdict(int)
    for n in all_notes:
        domains_map[n["domain"]] += 1
        for t in n["tags"]:
            tags_map[t] += 1

    json_payload = {
        "version": 1,
        "updated_at": now_str(),
        "vault_root": str(resolved_root),
        "layout": info["layout"],
        "counts": {
            "total": len(all_notes),
            "inbox": len(inbox_notes),
            "cards": len(card_notes),
        },
        "domains": dict(sorted(domains_map.items(), key=lambda kv: (-kv[1], kv[0]))),
        "tags": dict(sorted(tags_map.items(), key=lambda kv: (-kv[1], kv[0]))),
        "notes": all_notes,
    }
    json_path = info["json_index"]
    tmp_json = json_path.with_suffix(".json.tmp")
    tmp_json.write_text(json.dumps(json_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_json, json_path)

    updated_files = {"json_index": str(json_path)}

    # 2. 更新收件箱索引
    inbox_idx_path: Path = info["inbox_index"]
    inbox_header = (
        "---\n资产类型: 索引\n状态: 已澄清\n---\n\n"
        "# 视频与原始资料索引（收件箱）\n\n"
        "> 本页由 `baize-media-download` 自动维护。在标记区块外手写的内容会被完整保留。"
    )
    st_inbox = replace_managed_block(inbox_idx_path, inbox_header, render_inbox_index_block(inbox_notes))
    updated_files["inbox_index"] = {"path": str(inbox_idx_path), "status": st_inbox}

    # 3. 更新 02-知识卡/_索引.md（starter 模式或已存在 02-知识卡 时）
    if info["layout"] == "starter" or info["default_cards_dir"].is_dir():
        cards_idx_path: Path = info["cards_index"]
        if not cards_idx_path.exists() or has_managed_markers(cards_idx_path):
            cards_header = (
                "---\n资产类型: 索引\n状态: 已澄清\n---\n\n"
                "# 知识卡索引（按领域 & 标签速查）\n\n"
                "> 高价值视频提炼后的结构化方法论与工具速查。本页由 `baize-media-download` 自动维护。"
            )
            st_cards = replace_managed_block(cards_idx_path, cards_header, render_cards_index_block(card_notes))
            updated_files["cards_index"] = {"path": str(cards_idx_path), "status": st_cards}

    # 4. 更新 知识库总索引.md（仅在不存在或含托管标记时更新；绝不覆盖已有自定义总索引）
    master_path: Path = info["master_index"]
    if info["master_index_managed"]:
        master_header = (
            "---\n资产类型: 索引\n状态: 已澄清\n---\n\n"
            "# 个人知识库总索引\n\n"
            "> 可直接用 **Obsidian** 打开本目录（点击「打开本地仓库」选择本文件夹），或在命令行运行 `python3 scripts/kb.py search \"关键词\"` 秒搜全库。\n"
            "> 入口速查：[[02-知识卡/_索引|知识卡索引]] · [[01-收件箱/_索引|视频收件箱索引]]"
        )
        master_footer = (
            "---\n\n"
            "### 快速查找知识\n"
            "- **在 Obsidian 中**：按 `Cmd/Ctrl + O` 快速跳转标题，按 `Cmd/Ctrl + Shift + F` 全文搜索，或直接点上方表格。\n"
            "- **让 AI 帮你查**：直接对 AI 说「查一下我知识库里关于 XX 的笔记/视频」。"
        )
        st_master = replace_managed_block(
            master_path, master_header,
            render_master_index_block(all_notes, inbox_notes, card_notes),
            footer_template=master_footer,
        )
        updated_files["master_index"] = {"path": str(master_path), "status": st_master}
    else:
        updated_files["master_index"] = {"path": str(master_path), "status": "preserved_existing"}

    return {
        "status": "ok",
        "vault_root": str(resolved_root),
        "counts": json_payload["counts"],
        "files": updated_files,
    }


# ---------------- 创建知识卡 & 安全更新收件箱笔记 ----------------

def resolve_cards_dir(vault_root: Path, domain: str) -> Path:
    info = detect_vault_layout(vault_root)
    dom = (domain or "").strip()
    if info["layout"] == "multi_domain" and dom:
        # 精确或包含匹配已有领域目录（如 AI -> 03-AI/知识卡）
        for k, p in info["domain_card_dirs"].items():
            if k.lower() == dom.lower() or dom.lower() in k.lower():
                return p
    target = info["default_cards_dir"]
    target.mkdir(parents=True, exist_ok=True)
    return target


def create_card(
    title: str,
    domain: str = "未分类",
    summary: str = "",
    trigger: str = "",
    tags: list[str] | None = None,
    body: str = "",
    source: str = "",
    author: str = "",
    source_url: str = "",
    source_note: str = "",
    vault_root: Path | str | None = None,
    force: bool = False,
) -> dict:
    resolved_root, resolved_inbox = env_utils.resolve_vault_paths(vault_root)
    ensure_vault_initialized(resolved_root, resolved_inbox)

    cards_dir = resolve_cards_dir(resolved_root, domain)
    cards_dir.mkdir(parents=True, exist_ok=True)

    dom_clean = (domain or "未分类").strip() or "未分类"
    prefix = sanitize_filename(dom_clean, 14)
    title_clean = sanitize_filename(title, 44)
    fname = f"{prefix}-{title_clean}.md" if not title_clean.startswith(prefix) else f"{title_clean}.md"
    target = cards_dir / fname

    if target.exists() and not force:
        return {"status": "exists", "path": str(target)}

    tag_list = parse_tags_input(tags)
    tag_yaml = "[" + ", ".join(yaml_quote(t) for t in tag_list) + "]" if tag_list else "[]"

    # 处理关联原文 wikilink
    src_link_md = ""
    if source_note:
        sn = source_note.strip()
        if sn.endswith(".md"):
            sn = sn[:-3]
        # 若传的是绝对路径且在 vault 内，转成相对路径 wikilink
        try:
            sp = Path(source_note).expanduser().resolve()
            if sp.is_file():
                rel_s = sp.relative_to(resolved_root).as_posix()
                sn = rel_s[:-3] if rel_s.endswith(".md") else rel_s
        except Exception:
            pass
        src_link_md = f"[[{sn}]]"

    fm = [
        "---",
        f"来源: {yaml_quote(source or '视频提炼')}",
        f"作者: {yaml_quote(author)}",
        f"来源链接: {yaml_quote(source_url)}",
        f"收录日期: {today_str()}",
        "资产类型: 知识卡",
        f"领域: {yaml_quote(dom_clean)}",
        f"标签: {tag_yaml}",
        "状态: 已澄清",
        "置信度: 中",
        "实践状态: 未实践",
        f"一句话结论: {yaml_quote(summary)}",
        f"触发场景: {yaml_quote(trigger)}",
        f"关联原文: {yaml_quote(src_link_md)}",
        "---",
    ]

    lines = fm + [
        "",
        f"# {title.strip()}",
        "",
        "## 一句话结论",
        "",
        summary.strip() or "（待补充核心结论）",
        "",
        "## 适用场景",
        "",
        trigger.strip() or "（待补充何时调用这张知识卡）",
        "",
        "## 核心方法 / 可复用步骤",
        "",
        body.strip() or "1. （待补充可执行步骤与要点）",
        "",
        "## 来源与原文追溯",
        "",
    ]
    if src_link_md:
        lines.append(f"- 原始资料：{src_link_md}")
    if author:
        lines.append(f"- 原作者：{author}")
    if source_url:
        lines.append(f"- 原帖链接：{source_url}")
    if not (src_link_md or author or source_url):
        lines.append("- 来源：个人提炼整理")

    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    idx_res = rebuild_indexes(resolved_root, resolved_inbox)
    return {
        "status": "ok",
        "path": str(target),
        "wikilink": target.relative_to(resolved_root).as_posix()[:-3],
        "index": idx_res,
    }


def update_inbox_note(
    note_path: Path | str,
    domain: str | None = None,
    tags: list[str] | None = None,
    summary: str | None = None,
    ingest_status: str | None = None,
    notes_markdown: str | None = None,
    vault_root: Path | str | None = None,
) -> dict:
    """安全更新收件箱笔记的元数据与『处理备注（AI 拆解吸收区）』，绝不修改原始转写正文。"""
    p = Path(note_path).expanduser().resolve()
    if not p.is_file():
        return {"status": "error", "reason": f"笔记不存在：{p}"}

    raw = p.read_text(encoding="utf-8", errors="ignore")
    fm, body = parse_frontmatter(raw)

    # 重写 Frontmatter（保留原有全部字段，只更新显式传入项）
    if raw.startswith("---"):
        lines = raw.splitlines()
        end_idx = None
        for i in range(1, min(len(lines), 120)):
            if lines[i].strip() == "---":
                end_idx = i
                break
        if end_idx is not None:
            fm_lines = lines[1:end_idx]
            rest_body = "\n".join(lines[end_idx + 1 :])

            def upsert_fm_field(flines: list[str], key: str, formatted_val: str) -> list[str]:
                pat = re.compile(rf"^{re.escape(key)}\s*:")
                for idx, ln in enumerate(flines):
                    if pat.match(ln):
                        flines[idx] = f"{key}: {formatted_val}"
                        return flines
                flines.append(f"{key}: {formatted_val}")
                return flines

            if domain is not None and domain.strip():
                fm_lines = upsert_fm_field(fm_lines, "领域", yaml_quote(domain.strip()))
            if tags is not None:
                tlist = parse_tags_input(tags)
                fm_lines = upsert_fm_field(fm_lines, "标签", "[" + ", ".join(yaml_quote(t) for t in tlist) + "]")
            if summary is not None and summary.strip():
                fm_lines = upsert_fm_field(fm_lines, "一句话结论", yaml_quote(summary.strip()))
            if ingest_status is not None and ingest_status.strip():
                fm_lines = upsert_fm_field(fm_lines, "摄入状态", ingest_status.strip())

            body = rest_body
            new_fm = "---\n" + "\n".join(fm_lines) + "\n---"
        else:
            new_fm = ""
    else:
        new_fm = ""

    # 仅替换「## 处理备注（AI 拆解吸收区）」到下一个 ## 或 --- 页脚之间的内容
    if notes_markdown is not None and notes_markdown.strip():
        marker_re = re.compile(r"(^##\s+处理备注[^\n]*\n)(.*?)(?=^##\s+|^---\s*$|\Z)", re.MULTILINE | re.DOTALL)
        if marker_re.search(body):
            body = marker_re.sub(lambda m: m.group(1) + "\n" + notes_markdown.strip() + "\n\n", body, count=1)
        else:
            body = body.rstrip() + "\n\n## 处理备注（AI 拆解吸收区）\n\n" + notes_markdown.strip() + "\n"

    updated_content = (new_fm + "\n" + body.lstrip("\n")) if new_fm else body
    p.write_text(updated_content.rstrip() + "\n", encoding="utf-8")

    # 推断 vault_root 并自动刷新索引
    resolved_root = Path(vault_root).expanduser().resolve() if vault_root else env_utils.infer_vault_root_from_inbox(p.parent)
    idx_res = rebuild_indexes(resolved_root)
    return {"status": "ok", "path": str(p), "index": idx_res}


# ---------------- 毫秒级检索 ----------------

def tokenize_query(query: str) -> tuple[list[str], list[str]]:
    """返回 (主关键词列表, 中文二字切分兜底词列表)。"""
    q = (query or "").strip().lower()
    if not q:
        return [], []
    raw_tokens = [t for t in re.split(r"[\s,，、;；/+|]+", q) if t]
    bigrams = []
    for tok in raw_tokens:
        # 对长度 >= 4 的连续中文词补充 2-gram，提高无空格长中文查询召回率
        for seg in re.findall(r"[\u4e00-\u9fff]{4,}", tok):
            for i in range(len(seg) - 1):
                bg = seg[i : i + 2]
                if bg not in bigrams and bg not in raw_tokens:
                    bigrams.append(bg)
    return raw_tokens, bigrams


def extract_snippet(text: str, terms: list[str], max_len: int = 150) -> str:
    if not text:
        return ""
    low = text.lower()
    pos = -1
    for t in terms:
        idx = low.find(t.lower())
        if idx != -1:
            pos = idx
            break
    if pos == -1:
        return (text[:max_len] + "…") if len(text) > max_len else text
    start = max(0, pos - 40)
    end = min(len(text), start + max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return prefix + text[start:end].strip() + suffix


def index_is_stale(vault_root: Path, json_path: Path) -> bool:
    if not json_path.is_file():
        return True
    try:
        idx_mtime = json_path.stat().st_mtime
    except OSError:
        return True
    for dirpath, dirnames, filenames in os.walk(vault_root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if not fn.endswith(".md") or fn in INDEX_FILENAMES or fn.startswith("_索引"):
                continue
            try:
                if (Path(dirpath) / fn).stat().st_mtime > idx_mtime + 0.5:
                    return True
            except OSError:
                continue
    return False


def load_or_refresh_index(vault_root: Path, force_refresh: bool = False) -> dict:
    json_path = vault_root / JSON_INDEX_NAME
    if force_refresh or index_is_stale(vault_root, json_path):
        rebuild_indexes(vault_root)
    if json_path.is_file():
        try:
            return json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    rebuild_indexes(vault_root)
    return json.loads(json_path.read_text(encoding="utf-8"))


def search_kb(
    query: str = "",
    vault_root: Path | str | None = None,
    domain: str | None = None,
    asset_type: str | None = None,
    tag: str | None = None,
    limit: int = 10,
    refresh: bool = False,
) -> dict:
    resolved_root, _ = env_utils.resolve_vault_paths(vault_root)
    if not resolved_root.is_dir():
        return {
            "status": "empty",
            "vault_root": str(resolved_root),
            "query": query,
            "total_indexed": 0,
            "hits": [],
            "hint": "知识库目录尚未创建，可运行 python3 scripts/kb.py init 自动自建。",
        }

    data = load_or_refresh_index(resolved_root, force_refresh=refresh)
    notes = data.get("notes") or []
    q_clean = (query or "").strip()
    tokens, bigrams = tokenize_query(q_clean)

    dom_filter = (domain or "").strip().lower()
    type_filter = (asset_type or "").strip().lower()
    tag_filter = (tag or "").strip().lstrip("#").lower()

    scored = []
    for n in notes:
        if dom_filter and dom_filter not in (n.get("domain") or "").lower():
            continue
        if type_filter and type_filter != (n.get("asset_type") or "").lower():
            continue
        if tag_filter and not any(tag_filter in t.lower() for t in (n.get("tags") or [])):
            continue

        if not q_clean:
            scored.append((1.0, n, n.get("summary") or ""))
            continue

        title_l = (n.get("title") or "").lower()
        dom_l = (n.get("domain") or "").lower()
        author_l = (n.get("author") or "").lower()
        tags_l = " ".join(n.get("tags") or []).lower()
        summary_l = (n.get("summary") or "").lower()
        trigger_l = (n.get("trigger") or "").lower()
        notes_l = (n.get("notes_text") or "").lower()
        body_l = (n.get("body_text") or "").lower()

        score = 0.0
        matched_tokens = 0
        q_low = q_clean.lower()

        if q_low in title_l:
            score += 25.0
        if q_low in summary_l or q_low in trigger_l:
            score += 15.0
        if q_low in notes_l:
            score += 10.0

        for tok in tokens:
            tok_hit = False
            if tok in title_l:
                score += 10.0
                tok_hit = True
            if tok in tags_l or tok in dom_l or tok in author_l:
                score += 8.0
                tok_hit = True
            if tok in summary_l or tok in trigger_l or tok in notes_l:
                score += 6.0
                tok_hit = True
            if tok in body_l:
                score += 2.5
                tok_hit = True
            if tok_hit:
                matched_tokens += 1

        # 所有主词都命中给额外加权
        if tokens and matched_tokens == len(tokens):
            score += 8.0

        # 中文二字词兜底召回
        if score == 0.0 and bigrams:
            bg_hits = 0
            for bg in bigrams:
                if bg in title_l:
                    score += 3.0
                    bg_hits += 1
                elif bg in summary_l or bg in notes_l or bg in tags_l:
                    score += 2.0
                    bg_hits += 1
                elif bg in body_l:
                    score += 0.8
                    bg_hits += 1
            if bg_hits < min(2, len(bigrams)):
                score = 0.0

        if score <= 0.0:
            continue

        # 知识卡在同分时小幅优先于未提炼的原始资料
        if n.get("asset_type") == "知识卡":
            score += 2.0

        search_terms = [q_clean] + tokens + bigrams
        snippet_source = n.get("notes_text") or n.get("summary") or n.get("body_text") or ""
        if q_low in body_l and q_low not in snippet_source.lower():
            snippet_source = n.get("body_text") or snippet_source
        snippet = extract_snippet(snippet_source, search_terms)
        scored.append((round(score, 2), n, snippet))

    scored.sort(key=lambda item: (item[0], item[1].get("date", ""), item[1].get("mtime", 0)), reverse=True)
    hits = []
    for sc, n, snip in scored[:limit]:
        hits.append({
            "score": sc,
            "title": n["title"],
            "asset_type": n["asset_type"],
            "domain": n["domain"],
            "date": n["date"],
            "author": n.get("author", ""),
            "source": n.get("source", ""),
            "source_url": n.get("source_url", ""),
            "tags": n.get("tags", []),
            "summary": n.get("summary", ""),
            "snippet": snip,
            "wikilink": f"[[{n['wikilink']}]]",
            "rel_path": n["rel_path"],
            "path": str(resolved_root / n["rel_path"]),
        })

    return {
        "status": "ok",
        "vault_root": str(resolved_root),
        "query": q_clean,
        "total_indexed": len(notes),
        "matched": len(scored),
        "hits": hits,
    }


# ---------------- CLI ----------------

def main():
    ap = argparse.ArgumentParser(description="本地知识库自建、自动索引、知识卡生成与快速检索工具")
    ap.add_argument("--vault-root", default=None, help="知识库根目录（默认自动探测或 ~/Documents/Obsidian Vault）")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="自动初始化知识库目录与总索引（绝不覆盖已有自定义文件）")
    p_init.add_argument("--save-config", action="store_true", help="将此知识库路径记住为默认配置")

    sub.add_parser("reindex", help="扫描全库并刷新 Markdown 索引与 JSON 检索索引")

    p_search = sub.add_parser("search", help="按关键词 / 领域 / 标签 / 类型毫秒级检索知识库")
    p_search.add_argument("query", nargs="*", help="检索关键词（可传多个词，留空则按过滤条件列出）")
    p_search.add_argument("--domain", "-d", default=None, help="按领域过滤（如 AI / 内容创作）")
    p_search.add_argument("--type", "-t", dest="asset_type", default=None, help="按类型过滤（知识卡 / 原始资料）")
    p_search.add_argument("--tag", default=None, help="按标签过滤")
    p_search.add_argument("--limit", "-n", type=int, default=10, help="最多返回条数（默认 10）")
    p_search.add_argument("--refresh", action="store_true", help="强制重建索引后再查")

    p_card = sub.add_parser("card", help="创建结构化知识卡并自动刷新索引")
    p_card.add_argument("--title", required=True, help="知识卡标题")
    p_card.add_argument("--domain", default="未分类", help="所属领域（如 AI / 内容创作 / 效率工具）")
    p_card.add_argument("--summary", default="", help="一句话核心结论")
    p_card.add_argument("--trigger", default="", help="触发场景（什么时候会用到它）")
    p_card.add_argument("--tags", default="", help="标签，逗号分隔（如 AI,工作流,Obsidian）")
    p_card.add_argument("--body", default="", help="核心步骤与要点正文（Markdown）")
    p_card.add_argument("--body-file", default=None, help="从文件读取正文 Markdown")
    p_card.add_argument("--source", default="", help="来源平台（抖音 / 小红书 等）")
    p_card.add_argument("--author", default="", help="原作者")
    p_card.add_argument("--source-url", default="", help="原帖链接")
    p_card.add_argument("--source-note", default="", help="关联的收件箱原始资料路径或文件名")
    p_card.add_argument("--force", action="store_true", help="已存在同名卡片时强制覆盖")

    p_upd = sub.add_parser("update-note", help="安全更新收件箱笔记元数据与 AI 拆解吸收区（不碰原始转写）")
    p_upd.add_argument("note_path", help="收件箱笔记 .md 路径")
    p_upd.add_argument("--domain", default=None, help="更新领域")
    p_upd.add_argument("--tags", default=None, help="更新标签（逗号分隔）")
    p_upd.add_argument("--summary", default=None, help="更新一句话结论")
    p_upd.add_argument("--ingest-status", default=None, help="更新摄入状态（如 已处理）")
    p_upd.add_argument("--notes", default=None, help="写入「处理备注（AI 拆解吸收区）」的 Markdown")
    p_upd.add_argument("--notes-file", default=None, help="从文件读取「处理备注」Markdown")

    sub.add_parser("stats", help="查看知识库统计概览")

    p_list = sub.add_parser("list", help="列出最近的笔记或知识卡")
    p_list.add_argument("--domain", "-d", default=None)
    p_list.add_argument("--type", "-t", dest="asset_type", default=None)
    p_list.add_argument("--limit", "-n", type=int, default=15)

    args = ap.parse_args()

    if args.cmd == "init":
        res = ensure_vault_initialized(args.vault_root, save_to_config=args.save_config)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"✅ 知识库已就绪：{res['vault_root']}（模式：{res['layout']}）")
            if res["created"]:
                print("   新建：", ", ".join(res["created"]))
            cnt = res["index"]["counts"]
            print(f"   已建索引：知识卡 {cnt['cards']} 张 · 原始资料 {cnt['inbox']} 篇 · 全部 {cnt['total']} 篇")

    elif args.cmd == "reindex":
        res = rebuild_indexes(args.vault_root)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            cnt = res["counts"]
            print(f"✅ 索引刷新完成：{res['vault_root']}")
            print(f"   知识卡 {cnt['cards']} 张 · 原始资料 {cnt['inbox']} 篇 · 全部 {cnt['total']} 篇")
            for k, v in res["files"].items():
                if isinstance(v, dict):
                    print(f"   - {k}: {v['path']} ({v['status']})")
                else:
                    print(f"   - {k}: {v}")

    elif args.cmd == "search":
        q = " ".join(args.query).strip()
        res = search_kb(
            q, vault_root=args.vault_root, domain=args.domain,
            asset_type=args.asset_type, tag=args.tag, limit=args.limit, refresh=args.refresh,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"🔎 检索「{q or '全部'}」｜知识库：{res['vault_root']}｜命中 {res.get('matched', 0)}/{res.get('total_indexed', 0)} 篇")
            if not res["hits"]:
                print("   未找到匹配内容。" + (f" {res['hint']}" if res.get("hint") else ""))
            for i, h in enumerate(res["hits"], 1):
                tag_str = (" " + " ".join(f"#{t}" for t in h["tags"])) if h["tags"] else ""
                print(f"\n  {i}. [{h['asset_type']} | {h['domain']}] {h['title']} ({h['date']}){tag_str}")
                print(f"     路径：{h['path']}")
                if h["summary"]:
                    print(f"     结论：{h['summary']}")
                if h["snippet"] and h["snippet"] != h["summary"]:
                    print(f"     片段：{h['snippet']}")
                if h["source_url"]:
                    print(f"     原帖：{h['source_url']}")

    elif args.cmd == "card":
        body_txt = args.body
        if args.body_file:
            body_txt = Path(args.body_file).expanduser().read_text(encoding="utf-8")
        elif body_txt and "\\n" in body_txt and "\n" not in body_txt:
            body_txt = body_txt.replace("\\n", "\n")
        res = create_card(
            title=args.title,
            domain=args.domain,
            summary=args.summary,
            trigger=args.trigger,
            tags=parse_tags_input(args.tags),
            body=body_txt,
            source=args.source,
            author=args.author,
            source_url=args.source_url,
            source_note=args.source_note,
            vault_root=args.vault_root,
            force=args.force,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            if res["status"] == "ok":
                print(f"✅ 已生成知识卡并刷新索引：{res['path']}")
            else:
                print(f"⏭  知识卡已存在（加 --force 可覆盖）：{res['path']}")

    elif args.cmd == "update-note":
        notes_md = args.notes
        if args.notes_file:
            notes_md = Path(args.notes_file).expanduser().read_text(encoding="utf-8")
        elif notes_md and "\\n" in notes_md and "\n" not in notes_md:
            notes_md = notes_md.replace("\\n", "\n")
        res = update_inbox_note(
            args.note_path,
            domain=args.domain,
            tags=parse_tags_input(args.tags) if args.tags is not None else None,
            summary=args.summary,
            ingest_status=args.ingest_status,
            notes_markdown=notes_md,
            vault_root=args.vault_root,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            if res["status"] == "ok":
                print(f"✅ 已安全更新笔记并刷新索引：{res['path']}")
            else:
                print(f"❌ {res.get('reason')}", file=sys.stderr)
                sys.exit(1)

    elif args.cmd == "stats":
        resolved_root, _ = env_utils.resolve_vault_paths(args.vault_root)
        if not resolved_root.is_dir():
            res = {"status": "not_initialized", "vault_root": str(resolved_root)}
        else:
            data = load_or_refresh_index(resolved_root)
            res = {
                "status": "ok",
                "vault_root": data["vault_root"],
                "layout": data["layout"],
                "updated_at": data["updated_at"],
                "counts": data["counts"],
                "domains": data["domains"],
                "top_tags": dict(list((data.get("tags") or {}).items())[:20]),
            }
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            if res["status"] != "ok":
                print(f"⚠ 知识库尚未初始化：{res['vault_root']}（运行 python3 scripts/kb.py init 即可自动自建）")
            else:
                c = res["counts"]
                print(f"📚 知识库：{res['vault_root']}（模式：{res['layout']}，更新：{res['updated_at']}）")
                print(f"   总计 {c['total']} 篇 ｜ 知识卡 {c['cards']} 张 ｜ 收件箱原始资料 {c['inbox']} 篇")
                if res["domains"]:
                    print("   领域：" + " · ".join(f"{k}({v})" for k, v in res["domains"].items()))
                if res["top_tags"]:
                    print("   标签：" + " · ".join(f"#{k}({v})" for k, v in res["top_tags"].items()))

    elif args.cmd == "list":
        res = search_kb(
            "", vault_root=args.vault_root, domain=args.domain,
            asset_type=args.asset_type, limit=args.limit,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"📚 知识库最近列表（{res['vault_root']}，共索引 {res['total_indexed']} 篇）：")
            for i, h in enumerate(res["hits"], 1):
                print(f"  {i}. [{h['date']}] [{h['asset_type']}|{h['domain']}] {h['title']}")
                if h["summary"]:
                    print(f"     {h['summary']}")


if __name__ == "__main__":
    main()

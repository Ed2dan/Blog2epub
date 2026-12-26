#!/usr/bin/env python3
"""Translate a long-form article into Chinese with a 3-tier LLM fallback.

Gemini (primary) -> SiliconFlow -> OpenRouter free models.

- Extracts ordered content blocks from cached article HTML, or reads --source-json / --txt.
- Passes the entire English article as read-only reference context on every call.
- Paces requests and honours Retry-After / exponential backoff.
- Checkpoints after every batch and writes a completeness report.

API keys are read from GEMINI_API_KEY, SILICONFLOW_API_KEY, and OPENROUTER_API_KEY.
An optional --env-file or API_KEYS_ENV path can fill missing values.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.keys import TRANSLATE_KEY_NAMES, load_keys, resolve_env_file  # noqa: E402
from lib.translate_common import translate_with_fallback  # noqa: E402

SYSTEM_PROMPT = """你是一位顶级的中文思想类长文译者，长期为严肃刊物翻译英文政论、科技、产业与文明议题文章。请把英文文章翻译成自然、准确、有文采、毫无翻译腔的出版级中文，既适合阅读，也适合朗读收听。

翻译要求（必须严格遵守）：
1. 【完整无删减】逐句完整翻译每个内容块的全部内容与思想细节，严禁摘要、合并、跳句或遗漏任何例子、数字、转折、反问、引语与括号内容。
2. 【出版级中文】准确传达原意与语气，句子通顺、节奏自然、适合朗读；避免欧化长定语和生硬堆砌，合理断句。
3. 【全局语境与术语统一】参考全文语境和前文已译内容，确保人名、机构、作品名与核心概念前后完全统一。
4. 【标题】标题、小标题译为简洁有力的中文标题；id 为 0 的块是文章标题。
5. 【标点与格式】使用规范的中文全角标点；书名、报刊名用《》；不要出现整段或整句未翻译的英文（专有名词、缩写除外）。
6. 【严格 JSON 输出】只返回一个 JSON 数组，每个元素格式为 {"id": <整数编号>, "zh": "<中文译文>"}，数组长度和 id 必须与要求翻译的目标块完全一一对应，不要输出任何额外解释或 markdown 代码块。
"""


def norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def zh_len(text: str) -> int:
    return len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", text))


def extract_blocks_from_html(html_path: Path, content_selector: str = ".entry-content") -> list[dict]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "html.parser")
    container = soup.select_one(content_selector) or soup.select_one("article") or soup.body
    if container is None:
        raise RuntimeError(f"No article container found in {html_path}")
    blocks = []
    children = list(container.find_all(recursive=False)) or [container]
    for tag in children:
        if tag.name in ("div", "script", "style", "aside", "section", "hr", "nav"):
            inner = tag.find_all(["p", "h2", "h3", "h4", "blockquote", "li"])
            items = inner
            parent_name = tag.name
        elif tag.name in ("p", "h2", "h3", "h4", "blockquote", "ul", "ol", "figure", "pre"):
            items = tag.find_all("li") if tag.name in ("ul", "ol") else [tag]
            parent_name = tag.name
        else:
            continue
        for item in items:
            txt = norm_space(item.get_text())
            if not txt:
                continue
            low = txt.lower()
            if low.startswith("subscribe") or "sign up for" in low:
                continue
            block_tag = "li" if parent_name in ("ul", "ol") or item.name == "li" else (item.name or "p")
            if block_tag == "h4":
                block_tag = "h3"
            blocks.append({"id": len(blocks) + 1, "tag": block_tag, "en": txt, "en_words": len(txt.split())})
    if not blocks:
        raise RuntimeError(f"No article blocks extracted from {html_path}")
    return blocks


def extract_blocks_from_txt(txt_path: Path) -> list[dict]:
    raw = txt_path.read_text(encoding="utf-8")
    paras = [norm_space(p) for p in re.split(r"\n\s*\n", raw) if norm_space(p)]
    return [{"id": i, "tag": "p", "en": text, "en_words": len(text.split())} for i, text in enumerate(paras, 1)]


def validate_batch(batch: list[dict], parsed: list) -> tuple:
    expected = [block["id"] for block in batch]
    if not isinstance(parsed, list):
        return False, "Output is not a JSON list", {}
    mapping = {}
    for item in parsed:
        if not isinstance(item, dict) or "id" not in item or "zh" not in item:
            return False, f"Malformed item: {str(item)[:100]}", {}
        zh = norm_space(str(item["zh"]))
        if not zh:
            return False, f"Empty translation for id {item['id']}", {}
        mapping[int(item["id"])] = zh
    if sorted(mapping) != sorted(expected):
        return False, f"ID mismatch: missing={sorted(set(expected) - set(mapping))}, extra={sorted(set(mapping) - set(expected))}", {}
    for block in batch:
        zh = mapping[block["id"]]
        words = block["en_words"]
        chars = zh_len(zh)
        if words >= 20 and chars / words < 1.05:
            return False, f"Block {block['id']} looks truncated (en_words={words}, zh_chars={chars}, ratio={chars / words:.2f})", {}
        if words < 20 and chars == 0:
            return False, f"Block {block['id']} has no Chinese characters", {}
        runs = re.findall(r"(?:[A-Za-z][A-Za-z'’-]*\s+){7,}[A-Za-z]+", zh)
        if runs:
            return False, f"Block {block['id']} has untranslated English run: {runs[0][:80]}", {}
    return True, "ok", mapping


def build_user_prompt(batch, prev_context, full_ref, batch_label, extra_note=""):
    parts = []
    if full_ref:
        parts += [
            "【全篇英文原稿参考（只读全局语境，用于把握全篇主旨、语气、指代与术语一致，切勿整体输出这部分内容）】",
            full_ref,
            "",
        ]
    if prev_context:
        parts.append("【紧邻前文已译内容（仅供参考语气与术语衔接，不要包含在输出 JSON 中）】")
        for ctx in prev_context:
            parts.append(f"[id {ctx['id']}] EN: {ctx['en']}")
            parts.append(f"[id {ctx['id']}] ZH: {ctx['zh']}")
        parts.append("")
    parts.append(f"【请完整翻译以下目标内容块（{batch_label}），并严格按 JSON 数组返回，每个目标 id 恰好出现一次】")
    if extra_note:
        parts.append(f"【特别提醒】{extra_note}")
    parts.append(json.dumps([{"id": b["id"], "type": b["tag"], "en": b["en"]} for b in batch], ensure_ascii=False, indent=2))
    return "\n".join(parts)


def split_batches(units: list, n: int) -> list:
    total = sum(unit["en_words"] for unit in units)
    target = total / n
    batches, cur, acc = [], [], 0
    for unit in units:
        if cur and len(batches) < n - 1 and acc + unit["en_words"] > target and (target - acc) <= (acc + unit["en_words"] - target):
            batches.append(cur)
            cur, acc = [], 0
        cur.append(unit)
        acc += unit["en_words"]
    if cur:
        batches.append(cur)
    for i in range(len(batches) - 1):
        while len(batches[i]) > 1 and str(batches[i][-1]["tag"]).startswith("h"):
            batches[i + 1].insert(0, batches[i].pop())
    return batches


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--html", help="cached article HTML")
    src.add_argument("--source-json", help="pre-extracted source JSON {meta, blocks}")
    src.add_argument("--txt", help="plain-text article; blank-line paragraphs become blocks")
    parser.add_argument("--out-dir", default="output/articles", help="output directory (default: ./output/articles)")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--author", default="")
    parser.add_argument("--date", default="")
    parser.add_argument("--url", default="")
    parser.add_argument("--author-zh", default="", help="Chinese rendering of author for audio intro (optional)")
    parser.add_argument("--content-selector", default=".entry-content", help="CSS selector for article body HTML")
    parser.add_argument("--single-max-words", type=int, default=2800)
    parser.add_argument("--delay", type=float, default=3.0)
    parser.add_argument("--env-file", default=None, help="optional env file; process environment variables take priority")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    args.delay = max(2.5, args.delay)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    env_path = resolve_env_file(args.env_file)
    keys = load_keys(TRANSLATE_KEY_NAMES, env_file=env_path)
    print("Loaded providers:", [name for name in TRANSLATE_KEY_NAMES if keys.get(name)], flush=True)

    if args.source_json:
        src = json.loads(Path(args.source_json).read_text(encoding="utf-8"))
        blocks = src["blocks"]
    elif args.txt:
        blocks = extract_blocks_from_txt(Path(args.txt))
    else:
        blocks = extract_blocks_from_html(Path(args.html), args.content_selector)
    total_words = sum(block["en_words"] for block in blocks)
    print(f"Source: {len(blocks)} blocks, {total_words} English words", flush=True)
    (out / f"{args.slug}-source.json").write_text(
        json.dumps(
            {
                "meta": {
                    "title": args.title,
                    "author": args.author,
                    "date": args.date,
                    "url": args.url,
                    "slug": args.slug,
                },
                "blocks": blocks,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    title_unit = {"id": 0, "tag": "title", "en": args.title, "en_words": len(args.title.split())}
    units = [title_unit] + blocks
    full_ref = f"[id 0 | title] {args.title}\n" + "\n".join(f"[id {b['id']} | {b['tag']}] {b['en']}" for b in blocks)

    if total_words <= args.single_max_words:
        batches = [units]
    else:
        n = 2 if total_words <= 2 * args.single_max_words else 3
        batches = split_batches(units, n)
    print(
        f"Output batches: {len(batches)} -> "
        + ", ".join(f"{b[0]['id']}-{b[-1]['id']} ({sum(x['en_words'] for x in b)}w)" for b in batches),
        flush=True,
    )

    ckpt_path = out / f"{args.slug}-checkpoint.json"
    translated, models_used = {}, {}
    if ckpt_path.exists():
        ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
        translated = {int(k): v for k, v in ckpt.get("translated", {}).items()}
        models_used = ckpt.get("models_used", {})
        print(f"Resumed checkpoint: {len(translated)} units", flush=True)

    units_by_id = {unit["id"]: unit for unit in units}
    for bi, batch in enumerate(batches, 1):
        if all(block["id"] in translated for block in batch):
            continue
        first = batch[0]["id"]
        prev = []
        for pid in range(max(0, first - 3), first):
            if pid in translated:
                unit = units_by_id[pid]
                prev.append({"id": pid, "en": unit["en"], "zh": translated[pid]})
        label = f"第 {bi}/{len(batches)} 批，id {batch[0]['id']}–{batch[-1]['id']}"
        t0 = time.time()
        print(f"Batch {bi}/{len(batches)} ids {batch[0]['id']}-{batch[-1]['id']} ({sum(x['en_words'] for x in batch)}w)...", flush=True)

        def build_prompt(ref_ctx, extra_note, batch=batch, prev=prev, label=label):
            return build_user_prompt(batch, prev, ref_ctx, label, extra_note)

        mapping, used = translate_with_fallback(
            keys=keys,
            system_prompt=SYSTEM_PROMPT,
            build_prompt=build_prompt,
            validate=lambda parsed, batch=batch: validate_batch(batch, parsed),
            full_ref=full_ref,
            delay=args.delay,
            timeout=300,
            max_tokens=32768,
            retry_after_cap=90.0,
        )
        translated.update(mapping)
        models_used[used] = models_used.get(used, 0) + len(batch)
        ckpt_path.write_text(
            json.dumps({"translated": translated, "models_used": models_used}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"  done in {time.time() - t0:.1f}s via {used}", flush=True)

    src_ids = [block["id"] for block in blocks]
    tr_ids = sorted(k for k in translated if k != 0)
    id_match = src_ids == tr_ids and 0 in translated
    rows, warnings = [], []
    for block in blocks:
        zh = translated.get(block["id"], "")
        chars = zh_len(zh)
        ratio = chars / block["en_words"] if block["en_words"] else 0
        eng = re.findall(r"(?:[A-Za-z][A-Za-z'’-]*\s+){4,}[A-Za-z]+", zh)
        latin_words = re.findall(r"[A-Za-z]{3,}", zh)
        rows.append(
            {
                "id": block["id"],
                "tag": block["tag"],
                "en_words": block["en_words"],
                "zh_chars": chars,
                "ratio": round(ratio, 2),
                "latin_tokens": latin_words,
                "english_runs": eng,
            }
        )
        if not zh:
            warnings.append(f"block {block['id']} missing")
        elif block["en_words"] >= 20 and ratio < 1.1:
            warnings.append(f"block {block['id']} low ratio {ratio:.2f}")
        elif block["en_words"] >= 20 and ratio > 2.6:
            warnings.append(f"block {block['id']} high ratio {ratio:.2f}")
        if eng:
            warnings.append(f"block {block['id']} English run: {eng[0][:60]}")
    zh_title = translated.get(0, "")
    total_zh = sum(row["zh_chars"] for row in rows)
    overall = total_zh / total_words if total_words else 0
    body = [block for block in blocks if block["tag"] in ("p", "blockquote", "li")]
    report = {
        "id_match": id_match,
        "source_blocks": len(blocks),
        "translated_blocks": len(tr_ids),
        "en_words": total_words,
        "zh_chars": total_zh,
        "overall_ratio": round(overall, 3),
        "zh_title": zh_title,
        "models_used": models_used,
        "warnings": warnings,
        "per_block": rows,
        "head_first_2_paragraphs": [translated[block["id"]] for block in body[:2] if block["id"] in translated],
        "tail_last_2_paragraphs": [translated[block["id"]] for block in body[-2:] if block["id"] in translated],
    }
    (out / f"{args.slug}-completeness.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== COMPLETENESS ===")
    print(f"ID match: {id_match} ({len(tr_ids)}/{len(blocks)}) | title: {zh_title}")
    print(f"EN words {total_words} | ZH chars {total_zh} | overall ratio {overall:.2f}")
    print("Warnings:", warnings)
    print("Models used:", models_used)
    if not id_match:
        raise SystemExit("VALIDATION FAILED: translated block ids do not match the source")
    if warnings:
        print("VALIDATION NOT CLEAN - review before publishing", flush=True)

    result = {
        "meta": {
            "title": args.title,
            "title_zh": zh_title,
            "author": args.author,
            "author_zh": args.author_zh,
            "date": args.date,
            "url": args.url,
            "slug": args.slug,
        },
        "blocks": [dict(block, zh=translated[block["id"]]) for block in blocks],
    }
    (out / f"{args.slug}-zh.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    txt = [zh_title, ""]
    for block in blocks:
        txt.append(translated[block["id"]])
        txt.append("")
    (out / f"{args.slug}-zh.txt").write_text("\n".join(txt).strip() + "\n", encoding="utf-8")

    html_parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        f"<title>{html.escape(zh_title)}</title>",
        "</head>",
        "<body>",
        f"<p>原文：{html.escape(args.title)} — {html.escape(args.author)}（{html.escape(args.url)}）</p>",
        f"<p><strong>{html.escape(zh_title)}</strong></p>",
    ]
    for block in blocks:
        tag = block["tag"] if block["tag"] in ("h2", "h3", "blockquote") else "p"
        html_parts.append(f"<{tag}>{html.escape(translated[block['id']])}</{tag}>")
    html_parts += ["</body>", "</html>", ""]
    (out / f"{args.slug}-zh.html").write_text("\n".join(html_parts), encoding="utf-8")
    print(f"Saved {args.slug}-zh.json/.txt/.html and completeness report in {out}")


if __name__ == "__main__":
    main()

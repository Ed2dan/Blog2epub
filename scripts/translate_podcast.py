#!/usr/bin/env python3
"""Translate a podcast transcript into Chinese with a 3-tier LLM fallback.

Gemini (primary) -> SiliconFlow -> OpenRouter free models.

- Parses speaker turns from a YouTube VTT ('>>' markers) or a cleaned .txt transcript.
- Passes full-episode context plus rolling prior translated turns.
- Paces requests (--delay) and honours Retry-After / exponential backoff.
- Checkpoints every completed batch.
- Verifies head-to-tail completeness before writing JSON, TXT, and HTML.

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

SYSTEM_PROMPT = """你是一位顶级的中文播客与思想类长文译者，擅长将英文深度对谈节目翻译成自然流畅、地道克制、毫无翻译腔的中文口语。

翻译要求（必须严格遵守）：
1. 【完整无删减】逐句完整翻译每一轮发言的全部内容和思想细节，严禁摘要、合并、跳句或遗漏任何例子、转折、反问与口语衔接。
2. 【自然播客口语】符合受过良好教育的主持人进行深度思想对谈的语感：自然、有节奏、适合朗读收听；避免生硬的“的/地/得”堆砌和欧化长定语，合理断句。
3. 【全局语境与术语统一】参考全文语境和前文已译内容，确保人名、书名、历史与哲学概念前后完全统一。
4. 【标点与格式】使用规范的中文全角标点，不要保留多余的英文口癖（如孤立的“um”），但保留有语气作用的自然衔接词（如“没错”“对”“其实”“你看”）。不要出现整段未翻译的英文。
5. 【严格 JSON 输出】只返回一个 JSON 数组，每个元素格式为 {"turn": <整数编号>, "zh": "<中文译文>"}，数组长度和 turn 编号必须与输入完全一一对应，不要输出任何额外解释或 markdown 代码块。
"""


def norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_vtt_turns(vtt_path: Path) -> list[dict]:
    cues: list[list] = []
    cur = None
    for line in vtt_path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"(\d\d:\d\d:\d\d\.\d+) --> ", line)
        if match:
            cur = [match.group(1), []]
            cues.append(cur)
            continue
        if cur is not None and line.strip():
            cur[1].append(line.strip())

    flat: list[tuple[str, str]] = []
    prev: set[str] = set()
    for stamp, lines in cues:
        for line in lines:
            if line not in prev:
                flat.append((stamp, line.replace("&gt;", ">").replace("&lt;", "<").replace("&amp;", "&")))
        prev = set(lines)

    raw_turns: list[list[str]] = []
    for stamp, line in flat:
        parts = line.split(">>")
        for i, part in enumerate(parts):
            part = part.strip()
            if i > 0 or not raw_turns:
                raw_turns.append([stamp, part])
            elif part:
                raw_turns[-1][1] = (raw_turns[-1][1] + " " + part).strip()

    turns = []
    idx = 0
    for stamp, text in raw_turns:
        text = norm_space(text)
        if not text:
            continue
        idx += 1
        turns.append({"turn": idx, "timestamp": stamp, "en": text, "en_words": len(text.split())})
    return turns


def parse_txt_turns(txt_path: Path) -> list[dict]:
    """Treat blank-line-separated paragraphs as turns when no VTT is available."""
    raw = txt_path.read_text(encoding="utf-8")
    if "----" in raw:
        raw = raw.split("----", 1)[1]
    paras = [norm_space(p) for p in re.split(r"\n\s*\n", raw) if norm_space(p)]
    turns = []
    for i, text in enumerate(paras, 1):
        turns.append({"turn": i, "timestamp": "", "en": text, "en_words": len(text.split())})
    return turns


def build_batches(turns: list[dict], max_turns: int = 8, max_words: int = 850) -> list[list[dict]]:
    batches: list[list[dict]] = []
    cur: list[dict] = []
    cur_words = 0
    for turn in turns:
        words = turn["en_words"]
        if cur and (len(cur) >= max_turns or cur_words + words > max_words):
            batches.append(cur)
            cur, cur_words = [], 0
        cur.append(turn)
        cur_words += words
    if cur:
        batches.append(cur)
    return batches


def validate_batch(batch: list[dict], parsed: list[dict]) -> tuple[bool, str, dict[int, str]]:
    expected_ids = [turn["turn"] for turn in batch]
    if not isinstance(parsed, list):
        return False, "Output is not a JSON list", {}
    mapping: dict[int, str] = {}
    for item in parsed:
        if not isinstance(item, dict) or "turn" not in item or "zh" not in item:
            return False, f"Malformed item: {str(item)[:100]}", {}
        tid = int(item["turn"])
        zh = norm_space(str(item["zh"]))
        if not zh:
            return False, f"Empty translation for turn {tid}", {}
        mapping[tid] = zh
    if sorted(mapping.keys()) != sorted(expected_ids):
        missing = sorted(set(expected_ids) - set(mapping.keys()))
        extra = sorted(set(mapping.keys()) - set(expected_ids))
        return False, f"Turn ID mismatch: missing={missing}, extra={extra}", {}

    for turn in batch:
        tid = turn["turn"]
        en_w = turn["en_words"]
        zh = mapping[tid]
        zh_chars = len(re.sub(r"\s+", "", zh))
        if en_w >= 25:
            ratio = zh_chars / en_w
            if ratio < 1.05:
                return False, f"Turn {tid} looks truncated (en_words={en_w}, zh_chars={zh_chars}, ratio={ratio:.2f})", {}
        eng_runs = re.findall(r"(?:[A-Za-z][A-Za-z'’-]*\s+){13,}[A-Za-z]+", zh)
        if eng_runs:
            return False, f"Turn {tid} has untranslated English run: {eng_runs[0][:80]}", {}
    return True, "ok", mapping


def build_user_prompt(batch, prev_context, full_transcript_ref="", extra_note="") -> str:
    parts = []
    if full_transcript_ref:
        parts.append("【全篇英文原稿参考（只读全局语境，用于把握全篇主旨、指代与术语一致，切勿输出这部分内容）】")
        parts.append(full_transcript_ref)
        parts.append("")
    if prev_context:
        parts.append("【紧邻前文已译内容（仅供参考语气与术语衔接，不要包含在输出 JSON 中）】")
        for ctx in prev_context:
            parts.append(f"Turn {ctx['turn']} ({ctx['speaker_label']}) EN: {ctx['en'][:400]}")
            parts.append(f"Turn {ctx['turn']} ({ctx['speaker_label']}) ZH: {ctx['zh'][:400]}")
        parts.append("")
    parts.append("【请完整翻译以下目标轮次，并严格按 JSON 数组返回】")
    if extra_note:
        parts.append(f"【特别提醒】{extra_note}")
    payload = [{"turn": t["turn"], "speaker": t["speaker_label"], "en": t["en"]} for t in batch]
    parts.append(json.dumps(payload, ensure_ascii=False, indent=2))
    return "\n".join(parts)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--vtt", help="source WebVTT transcript")
    src.add_argument("--txt", help="cleaned plain-text transcript (paragraphs become turns)")
    parser.add_argument("--out-prefix", required=True, help="output path prefix, e.g. output/podcasts/ep01")
    parser.add_argument("--title", required=True)
    parser.add_argument("--url", default="")
    parser.add_argument("--host1-label", default="主持人")
    parser.add_argument("--host1-voice", default="zh-CN-YunjianNeural")
    parser.add_argument("--host2-label", default="嘉宾")
    parser.add_argument("--host2-voice", default="zh-CN-YunxiNeural")
    parser.add_argument("--first-speaker", choices=["HOST1", "HOST2"], default="HOST1")
    parser.add_argument("--max-turns", type=int, default=8)
    parser.add_argument("--max-words", type=int, default=850)
    parser.add_argument("--delay", type=float, default=2.5, help="pacing delay (seconds) between API batches")
    parser.add_argument("--no-full-context", action="store_true", help="disable full-episode reference context")
    parser.add_argument("--env-file", default=None, help="optional env file; process environment variables take priority")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    env_path = resolve_env_file(args.env_file)
    keys = load_keys(TRANSLATE_KEY_NAMES, env_file=env_path)
    print("Loaded providers:", [name for name in TRANSLATE_KEY_NAMES if keys.get(name)], flush=True)

    turns = parse_vtt_turns(Path(args.vtt)) if args.vtt else parse_txt_turns(Path(args.txt))
    print(f"Parsed {len(turns)} turns, {sum(t['en_words'] for t in turns)} English words", flush=True)

    for i, turn in enumerate(turns):
        is_first = (i % 2 == 0) if args.first_speaker == "HOST1" else (i % 2 == 1)
        turn["speaker"] = "HOST1" if is_first else "HOST2"
        turn["speaker_label"] = args.host1_label if is_first else args.host2_label
        turn["voice"] = args.host1_voice if is_first else args.host2_voice

    full_transcript_ref = ""
    if not args.no_full_context:
        full_transcript_ref = "\n".join(f"[T{t['turn']:03d} {t['speaker_label']}] {t['en']}" for t in turns)

    out_prefix = Path(args.out_prefix)
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    ckpt_path = Path(f"{out_prefix}-checkpoint.json")
    translated: dict[int, str] = {}
    models_used: dict[str, int] = {}

    if ckpt_path.exists():
        ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
        translated = {int(k): v for k, v in ckpt.get("translated", {}).items()}
        models_used = ckpt.get("models_used", {})
        print(f"Resumed checkpoint: {len(translated)}/{len(turns)} turns already translated", flush=True)

    batches = build_batches(turns, max_turns=args.max_turns, max_words=args.max_words)
    print(f"Total batches: {len(batches)}", flush=True)

    for bi, batch in enumerate(batches, 1):
        if all(turn["turn"] in translated for turn in batch):
            continue
        first_tid = batch[0]["turn"]
        prev_ctx = []
        for prev_tid in range(max(1, first_tid - 3), first_tid):
            if prev_tid in translated:
                prev_turn = turns[prev_tid - 1]
                prev_ctx.append(
                    {
                        "turn": prev_tid,
                        "speaker_label": prev_turn["speaker_label"],
                        "en": prev_turn["en"],
                        "zh": translated[prev_tid],
                    }
                )
        word_sum = sum(turn["en_words"] for turn in batch)
        t0 = time.time()
        print(f"Batch {bi}/{len(batches)} (turns {batch[0]['turn']}-{batch[-1]['turn']}, {word_sum}w)...", flush=True)

        def build_prompt(ref_ctx, extra_note, batch=batch, prev_ctx=prev_ctx):
            return build_user_prompt(batch, prev_ctx, full_transcript_ref=ref_ctx, extra_note=extra_note)

        mapping, used = translate_with_fallback(
            keys=keys,
            system_prompt=SYSTEM_PROMPT,
            build_prompt=build_prompt,
            validate=lambda parsed, batch=batch: validate_batch(batch, parsed),
            full_ref=full_transcript_ref,
            delay=args.delay,
        )
        translated.update(mapping)
        models_used[used] = models_used.get(used, 0) + len(batch)
        ckpt_path.write_text(
            json.dumps({"translated": translated, "models_used": models_used}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"  done in {time.time() - t0:.1f}s via {used} ({len(translated)}/{len(turns)})", flush=True)
        time.sleep(args.delay)

    if len(translated) != len(turns):
        raise SystemExit(f"Turn count mismatch: {len(translated)} vs {len(turns)}")
    ratios = []
    warnings = []
    total_zh_chars = 0
    for turn in turns:
        zh = translated[turn["turn"]]
        turn["zh"] = zh
        zh_len = len(re.sub(r"\s+", "", zh))
        total_zh_chars += zh_len
        ratio = zh_len / max(1, turn["en_words"])
        ratios.append((ratio, turn["turn"], turn["en_words"], zh_len))
        if turn["en_words"] >= 20 and (ratio < 1.15 or ratio > 4.5):
            warnings.append((turn["turn"], turn["en_words"], zh_len, round(ratio, 2)))

    out_turns = []
    para_no = 0
    for turn in turns:
        para_no += 1
        paragraph = {
            "para": para_no,
            "turn": turn["turn"],
            "timestamp": turn["timestamp"],
            "speaker": turn["speaker"],
            "speaker_label": turn["speaker_label"],
            "voice": turn["voice"],
            "en": turn["en"],
            "zh": turn["zh"],
        }
        out_turns.append(
            {
                "turn": turn["turn"],
                "timestamp": turn["timestamp"],
                "speaker": turn["speaker"],
                "speaker_label": turn["speaker_label"],
                "voice": turn["voice"],
                "en_words": turn["en_words"],
                "en": turn["en"],
                "zh": turn["zh"],
                "paragraphs": [paragraph],
            }
        )

    json_path = Path(f"{out_prefix}-dialogue-turns.json")
    txt_path = Path(f"{out_prefix}-zh-dialogue.txt")
    html_path = Path(f"{out_prefix}-zh.html")
    payload = {
        "episode": args.title,
        "url": args.url,
        "models_used": models_used,
        "voices": {"HOST1": args.host1_voice, "HOST2": args.host2_voice},
        "labels": {"HOST1": args.host1_label, "HOST2": args.host2_label},
        "turn_count": len(out_turns),
        "paragraph_count": para_no,
        "total_en_words": sum(t["en_words"] for t in turns),
        "total_zh_chars": total_zh_chars,
        "turns": out_turns,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    txt_lines = [args.title, f"原视频：{args.url}" if args.url else "", ""]
    for turn in out_turns:
        for para in turn["paragraphs"]:
            txt_lines.append(f"[{para['turn']:03d}] {para['speaker_label']}：{para['zh']}")
            txt_lines.append("")
    txt_path.write_text("\n".join(txt_lines), encoding="utf-8")

    html_parts = [f"<p>原视频：{html.escape(args.title)}（{html.escape(args.url)}）</p>"]
    for turn in out_turns:
        for para in turn["paragraphs"]:
            html_parts.append(f"<p><strong>{html.escape(para['speaker_label'])}：</strong>{html.escape(para['zh'])}</p>")
    html_path.write_text("\n".join(html_parts) + "\n", encoding="utf-8")

    host1_turns = sum(1 for turn in out_turns if turn["speaker"] == "HOST1")
    host2_turns = sum(1 for turn in out_turns if turn["speaker"] == "HOST2")
    print("\n=== TRANSLATION & HEAD-TO-TAIL VERIFICATION ===", flush=True)
    print(f"Models used: {models_used}")
    print(f"Turns: {len(out_turns)} (HOST1={host1_turns}, HOST2={host2_turns}) | Paragraphs: {para_no}")
    print(
        f"EN words: {payload['total_en_words']} | ZH chars: {total_zh_chars} | "
        f"Overall ratio: {total_zh_chars / max(1, payload['total_en_words']):.2f} zh_chars/en_word"
    )
    ratios_ge20 = [item for item in ratios if item[2] >= 20]
    if ratios_ge20:
        min_r = min(ratios_ge20, key=lambda item: item[0])
        max_r = max(ratios_ge20, key=lambda item: item[0])
        print(
            f"Turns >=20w ratio range: min={min_r[0]:.2f} (T{min_r[1]}, {min_r[2]}w->{min_r[3]}c), "
            f"max={max_r[0]:.2f} (T{max_r[1]}, {max_r[2]}w->{max_r[3]}c)"
        )
    print(f"Outlier warnings: {warnings}")
    print("\nHEAD (First 3 turns):")
    for turn in out_turns[:3]:
        print(f"  T{turn['turn']:03d} [{turn['speaker_label']}] ({turn['en_words']}w -> {len(turn['zh'])}c): {turn['zh'][:220]}")
    print("\nTAIL (Last 3 turns):")
    for turn in out_turns[-3:]:
        print(f"  T{turn['turn']:03d} [{turn['speaker_label']}] ({turn['en_words']}w -> {len(turn['zh'])}c): {turn['zh']}")
    print(f"\nSaved: {json_path}, {txt_path}, {html_path}")


if __name__ == "__main__":
    main()

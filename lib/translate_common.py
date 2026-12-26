"""Shared LLM translation helpers: 3-tier provider fallback, pacing, retries, redaction."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

from lib.keys import TRANSLATE_KEY_NAMES, redact

GEMINI_MODELS = [
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
SILICONFLOW_MODELS = [
    "deepseek-ai/DeepSeek-V3",
    "Qwen/Qwen3-32B",
    "Qwen/Qwen2.5-7B-Instruct",
]
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELS = [
    "z-ai/glm-5.3:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "google/gemma-4-31b-it:free",
    "openrouter/free",
]
OPENROUTER_CONTEXT_TOKENS = {
    "z-ai/glm-5.3:free": 1_000_000,
    "nvidia/nemotron-3-ultra-550b-a55b:free": 1_000_000,
    "google/gemma-4-31b-it:free": 256_000,
    "openrouter/free": 200_000,
}
OPENROUTER_HEADERS_EXTRA = {
    "HTTP-Referer": "https://edwardan1.substack.com",
    "X-Title": "Podcast & Essay Translator",
}

_last_call = [0.0]


class EmbeddedProviderError(Exception):
    """Provider returned an error inside an HTTP 200 body."""

    def __init__(self, code: int, body: str):
        super().__init__(f"embedded error {code}: {body}")
        self.code = code
        self.body = body


def estimate_tokens(text: str) -> int:
    cjk = len(re.findall(r"[㐀-鿿豈-﫿]", text))
    return int((len(text) - cjk) / 3 + cjk * 1.2) + 64


def is_context_length_error(code: int, body: str) -> bool:
    body_l = (body or "").lower()
    if code not in (400, 413, 422):
        return False
    return any(
        key in body_l
        for key in (
            "context length",
            "context_length",
            "maximum context",
            "too many tokens",
            "prompt is too long",
            "input is too long",
            "token limit",
            "context window",
            "exceeds the maximum",
            "reduce the length",
        )
    )


def fit_reference(ref: str, budget_tokens: int, fixed_tokens: int) -> str:
    if not ref:
        return ref
    avail = budget_tokens - fixed_tokens
    if estimate_tokens(ref) <= avail:
        return ref
    if avail < 500:
        return ""
    lo, hi = 0, len(ref)

    def cand(n: int) -> str:
        head = int(n * 0.6)
        tail = n - head
        return ref[:head] + "\n[... reference trimmed to fit model context ...]\n" + (ref[len(ref) - tail :] if tail else "")

    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(cand(mid)) <= avail:
            lo = mid
        else:
            hi = mid - 1
    return cand(lo)


def parse_openrouter_response(data) -> str:
    if isinstance(data, dict) and data.get("error") and not data.get("choices"):
        err = data["error"] or {}
        code = err.get("code", 502) if isinstance(err, dict) else 502
        try:
            code = int(code)
        except (TypeError, ValueError):
            code = 502
        raise EmbeddedProviderError(code, str(err)[:300])
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"OpenRouter returned no choices: {str(data)[:200]}")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError("OpenRouter output truncated (finish_reason=length)")
    content = (choice.get("message") or {}).get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    content = (content or "").strip()
    if not content:
        raise RuntimeError("OpenRouter returned empty content")
    return content


def extract_json_array(raw: str) -> list:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON array found in response (len={len(raw)})")
    return json.loads(text[start : end + 1])


def pace(delay: float) -> None:
    wait = delay - (time.time() - _last_call[0])
    if _last_call[0] and wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()


def provider_chain(keys: dict[str, str]) -> list[tuple[str, str]]:
    """Gemini models, then SiliconFlow, then OpenRouter free models."""
    providers: list[tuple[str, str]] = []
    if keys.get("GEMINI_API_KEY"):
        providers.extend(("gemini", model) for model in GEMINI_MODELS)
    if keys.get("SILICONFLOW_API_KEY"):
        providers.extend(("siliconflow", model) for model in SILICONFLOW_MODELS)
    if keys.get("OPENROUTER_API_KEY"):
        providers.extend(("openrouter", model) for model in OPENROUTER_MODELS)
    return providers


def call_gemini(api_key: str, model: str, system_prompt: str, user_prompt: str, timeout: int = 180, max_tokens: int = 16384) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.25,
            "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    cands = data.get("candidates") or []
    if not cands:
        raise RuntimeError(f"Gemini returned no candidates: {str(data)[:200]}")
    parts = cands[0].get("content", {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if "text" in part and not part.get("thought")).strip()
    if not text:
        raise RuntimeError(f"Gemini returned empty text: finishReason={cands[0].get('finishReason')}")
    finish = cands[0].get("finishReason")
    if finish and finish not in ("STOP", "MAX_TOKENS"):
        raise RuntimeError(f"Gemini finishReason={finish}")
    if finish == "MAX_TOKENS":
        raise RuntimeError("Gemini output truncated (finishReason=MAX_TOKENS)")
    return text


def call_siliconflow(api_key: str, model: str, system_prompt: str, user_prompt: str, timeout: int = 180) -> str:
    url = "https://api.siliconflow.cn/v1/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.25,
        "max_tokens": 8192,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if "Qwen3" in model:
        payload["enable_thinking"] = False
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choice = data["choices"][0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError("SiliconFlow output truncated (finish_reason=length)")
    return choice["message"]["content"].strip()


def call_openrouter(api_key: str, model: str, system_prompt: str, user_prompt: str, timeout: int = 180, max_tokens: int = 16384) -> str:
    payload = {
        "model": model,
        "temperature": 0.25,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        **OPENROUTER_HEADERS_EXTRA,
    }
    req = urllib.request.Request(
        OPENROUTER_URL, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return parse_openrouter_response(data)


def call_provider(prov: str, model: str, keys: dict[str, str], system_prompt: str, user_prompt: str, timeout: int, max_tokens: int) -> str:
    if prov == "gemini":
        return call_gemini(keys["GEMINI_API_KEY"], model, system_prompt, user_prompt, timeout=timeout, max_tokens=max_tokens)
    if prov == "siliconflow":
        return call_siliconflow(keys["SILICONFLOW_API_KEY"], model, system_prompt, user_prompt, timeout=timeout)
    return call_openrouter(keys["OPENROUTER_API_KEY"], model, system_prompt, user_prompt, timeout=timeout, max_tokens=max_tokens)


def translate_with_fallback(
    *,
    keys: dict[str, str],
    system_prompt: str,
    build_prompt,
    validate,
    full_ref: str,
    delay: float,
    timeout: int = 180,
    max_tokens: int = 16384,
    retry_after_cap: float = 60.0,
    callers: dict | None = None,
    sleeper=time.sleep,
) -> tuple[dict, str]:
    """Call Gemini, then SiliconFlow, then OpenRouter until validate() accepts a batch.

    `build_prompt(ref_ctx, extra_note) -> str`
    `validate(parsed) -> (ok, reason, mapping)`
    `callers` may override provider callables for tests: {gemini, siliconflow, openrouter}.
    """
    providers = provider_chain(keys)
    if not providers:
        raise RuntimeError(
            "No GEMINI_API_KEY, SILICONFLOW_API_KEY or OPENROUTER_API_KEY found "
            "in the environment or optional --env-file / API_KEYS_ENV"
        )
    last_err = ""
    extra_note = ""
    callers = callers or {}

    def invoke(prov: str, model: str, prompt: str) -> str:
        if prov in callers:
            return callers[prov](keys.get({
                "gemini": "GEMINI_API_KEY",
                "siliconflow": "SILICONFLOW_API_KEY",
                "openrouter": "OPENROUTER_API_KEY",
            }[prov], ""), model, prompt)
        return call_provider(prov, model, keys, system_prompt, prompt, timeout, max_tokens)

    for prov, model in providers:
        ref_ctx = full_ref
        if prov == "openrouter" and ref_ctx:
            fixed = estimate_tokens(system_prompt) + estimate_tokens(build_prompt("", extra_note)) + max_tokens
            window = OPENROUTER_CONTEXT_TOKENS.get(model, 200_000)
            fitted = fit_reference(ref_ctx, int(window * 0.9), fixed)
            if fitted != ref_ctx:
                print(f"    [context] trimmed full reference for {model} ({window} token window)", flush=True)
            ref_ctx = fitted
        attempt = 0
        while attempt < 3:
            prompt = build_prompt(ref_ctx, extra_note)
            pace(delay)
            try:
                raw = invoke(prov, model, prompt)
                parsed = extract_json_array(raw)
                ok, reason, mapping = validate(parsed)
                if ok:
                    return mapping, f"{prov}:{model}"
                last_err = f"{prov}:{model} validation failed: {reason}"
                print(f"    [retry {attempt + 1}] {redact(last_err, keys)}", flush=True)
                extra_note = (
                    f"上次输出未通过校验（{reason}），请务必逐句完整翻译，不要省略或截断，且严格匹配编号。"
                )
                sleeper(2)
                attempt += 1
            except (urllib.error.HTTPError, EmbeddedProviderError) as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    code = exc.code
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    body = exc.read().decode(errors="replace")[:300].replace("\n", " ")
                else:
                    code, retry_after, body = exc.code, None, exc.body.replace("\n", " ")
                last_err = redact(f"{prov}:{model} HTTP {code}: {body}", keys)
                print(f"    [http {code}] {prov}:{model} (attempt {attempt + 1}, Retry-After={retry_after})", flush=True)
                if ref_ctx and is_context_length_error(code, body):
                    print(f"    [context] {prov}:{model} context-length error; retrying without full reference", flush=True)
                    ref_ctx = ""
                    continue
                if code in (429, 500, 502, 503, 504):
                    wait = 2 ** (attempt + 2)
                    if retry_after:
                        try:
                            wait = max(wait, min(retry_after_cap, float(retry_after)))
                        except ValueError:
                            pass
                    sleeper(wait)
                    attempt += 1
                    if code == 429 and attempt >= 2:
                        break
                else:
                    break
            except Exception as exc:
                last_err = redact(f"{prov}:{model} error: {exc}", keys)
                print(f"    [err] {last_err} (attempt {attempt + 1})", flush=True)
                sleeper(2 ** (attempt + 2))
                attempt += 1
    raise RuntimeError(f"All providers failed: {last_err}")

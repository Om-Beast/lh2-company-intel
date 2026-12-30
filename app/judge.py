"""LLM judge: turns stored signals into a structured, grounded verdict.

The LLM proposes; the code disposes:
  * every claim must cite a signal id that exists and succeeded, otherwise it is dropped
  * confidence is capped by how much independent evidence we actually have
  * with fewer than 2 working signals the fit is forced to "unknown"
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import settings
from app.signals import SIGNAL_IDS
from app.util import clip

Fit = Literal["strong", "moderate", "weak", "unknown"]
FACTORS = ("vertical", "data_depth", "rights", "openness", "reachability")


class Claim(BaseModel):
    claim: str
    signal: str

    @field_validator("signal")
    @classmethod
    def _norm(cls, v: str) -> str:
        m = re.search(r"S\d+", v.upper())
        return m.group(0) if m else v.strip().upper()


class Verdict(BaseModel):
    fit: Fit
    confidence: float = Field(ge=0, le=1)
    summary: str
    likely_data_assets: list[str] = Field(default_factory=list)
    evidence: list[Claim] = Field(default_factory=list)
    counter_evidence: list[Claim] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    follow_up_question: str
    contact_role: str = ""
    # 1-5 per factor of the fit definition; makes the reasoning inspectable, not just the final label
    scores: dict[str, int] = Field(default_factory=dict)

    @field_validator("scores", mode="before")
    @classmethod
    def _scores(cls, v) -> dict[str, int]:
        out = {}
        for k in FACTORS:
            try:
                out[k] = max(1, min(5, int(round(float((v or {}).get(k))))))
            except (TypeError, ValueError):
                continue
        return out

    @field_validator("fit", mode="before")
    @classmethod
    def _fit(cls, v: str) -> str:
        return str(v).strip().lower()


FIT_DEFINITION = """\
FIT means: how likely this company owns proprietary, licensable data that LH2 AI Labs can turn into
post-training data or RL environments for frontier AI labs, and how reachable a data partnership is.
LH2's priority verticals: coding (large real codebases, developer workflows), healthcare (clinical,
diagnostics, care records), finance (lending, payments, insurance, accounting documents),
audio/voice (calls, speech in Indian languages), and computer-use / business workflows (SaaS products
whose users do multi-step work in software).

Judge five factors, each only from the signals:
1. Vertical: is the core business in one of those verticals?
2. Data depth: years operating, product scale, users, engineering team size, open roles.
3. Rights: does the company itself own the data (own platform/product), or does it belong to its clients?
4. Openness: cost pressure, layoffs, AI interest, a need for non-dilutive revenue.
5. Reachability: an Indian startup or mid-size company with visible founders is easier than a giant.

Fit levels:
- strong: core business in an LH2 vertical, several years of its own product data, likely owns the rights.
- moderate: right vertical but thin data or unclear rights, OR rich own data outside the core verticals.
- weak: little proprietary data (content/media site, agency, reseller, tiny company) or data owned by clients.
- unknown: the signals are too thin to judge. Never guess.
Health and finance data need de-identification: list it as a risk, it does not lower fit by itself.
"""

PROMPTS = {
    # v1 kept on purpose: README compares v1 vs v2 on the eval set.
    "v1": """You assess companies for LH2 AI Labs, a training-data company.
{fit}
Return JSON with keys: fit, confidence (0-1), summary, likely_data_assets, evidence, counter_evidence,
risks, follow_up_question, contact_role. evidence and counter_evidence are lists of {{"claim","signal"}}.""",
    "v2": """You are a sharp analyst in LH2 AI Labs' founder's office. You prepare the GTM team before
they call a company about a data partnership. You reason from evidence, never from reputation alone.

{fit}

Rules:
- Use ONLY the signals given. Every claim must cite one signal id like "S2". No citation, no claim.
- Give reasoning, not a description: say WHY each fact raises or lowers fit.
- Always fill counter_evidence with what argues against your call (or what is missing).
- If signals conflict, are thin, or only describe marketing copy, lower your confidence.
- likely_data_assets: concrete guesses a GTM caller can verify, e.g. "~6 years of SME loan
  applications and repayment histories". Mark each as a guess by the evidence it rests on.
- follow_up_question: ONE question the caller should ask that would most change the verdict.
- contact_role: who to approach first (e.g. "CTO", "Head of Data", "Founder/CEO").
- summary: 1-2 sentences, the call and the main reason.
- scores: rate each of the five factors 1 (bad) to 5 (great). The fit must follow from them:
  strong needs vertical >= 4, data_depth >= 3 and rights >= 3.

Return ONLY a JSON object with exactly these keys:
{{"fit": "strong|moderate|weak|unknown", "confidence": 0.0-1.0, "summary": "...",
  "scores": {{"vertical": 1-5, "data_depth": 1-5, "rights": 1-5, "openness": 1-5, "reachability": 1-5}},
  "likely_data_assets": ["..."], "evidence": [{{"claim": "...", "signal": "S1"}}],
  "counter_evidence": [{{"claim": "...", "signal": "S4"}}], "risks": ["..."],
  "follow_up_question": "...", "contact_role": "..."}}""",
}


def evidence_pack(name: str, website: str | None, results: list[dict]) -> tuple[str, set[str]]:
    """Signals as compact text for the LLM, plus the set of ids that actually succeeded."""
    ok_ids: set[str] = set()
    parts = [f"Company: {name}", f"Website: {website or 'unknown'}", ""]
    for r in sorted(results, key=lambda r: SIGNAL_IDS.get(r["source"], "S9")):
        sid = SIGNAL_IDS.get(r["source"], "S9")
        if r["ok"]:
            ok_ids.add(sid)
            body = clip(json.dumps(r["data"], ensure_ascii=False, default=str), 2200)
            parts.append(f"[{sid}] {r['source']} ({r['method']}, {r.get('url') or ''}): {body}")
        else:
            parts.append(f"[{sid}] {r['source']}: FAILED ({r.get('error')}) - do not cite")
    return "\n".join(parts), ok_ids


CAP_BY_SIGNALS = {0: 0.0, 1: 0.3, 2: 0.5, 3: 0.65, 4: 0.8, 5: 0.9, 6: 0.95}


def ground(v: Verdict, ok_ids: set[str]) -> tuple[Verdict, float, float]:
    """Applies the code-side rules. Returns (verdict, llm_confidence, cap)."""
    llm_conf = v.confidence
    v.evidence = [c for c in v.evidence if c.signal in ok_ids]
    v.counter_evidence = [c for c in v.counter_evidence if c.signal in ok_ids]
    cited = {c.signal for c in v.evidence + v.counter_evidence}
    cap = CAP_BY_SIGNALS.get(len(ok_ids), 0.95)
    if len(cited) < 2:
        cap = min(cap, 0.45)  # a verdict resting on one source is a hunch, not a finding
    if not v.evidence and v.fit != "unknown":
        cap = min(cap, 0.3)
    s = v.scores
    if v.fit == "strong" and s and (s.get("vertical", 5) < 4 or s.get("data_depth", 5) < 3 or s.get("rights", 5) < 3):
        # The label and its own factor scores disagree: keep the call, but trust it less and say so.
        cap = min(cap, 0.5)
        v.risks = ["Fit label is stronger than its factor scores; verify on the call."] + v.risks
    if len(ok_ids) < 2:
        v.fit = "unknown"
        v.risks = ["Too few signals succeeded to judge."] + v.risks
    v.confidence = round(min(llm_conf, cap), 2)
    return v, llm_conf, cap


# ---------- providers ----------


class LLMError(Exception):
    pass


class RateLimited(LLMError):
    pass


def _retryable(e: BaseException) -> bool:
    return isinstance(e, RateLimited) or (isinstance(e, httpx.HTTPError) and not isinstance(e, httpx.HTTPStatusError))


@dataclass
class LLMReply:
    text: str
    model: str
    tokens: int


@retry(retry=retry_if_exception(_retryable), stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=20), reraise=True)
async def _groq(client: httpx.AsyncClient, system: str, user: str) -> LLMReply:
    if not settings.groq_api_key:
        raise LLMError("GROQ_API_KEY not set")
    body = {"model": settings.groq_model, "temperature": 0.2, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    url, headers = "https://api.groq.com/openai/v1/chat/completions", {"Authorization": f"Bearer {settings.groq_api_key}"}
    r = await client.post(url, headers=headers, json=body, timeout=60)
    if r.status_code == 400 and "response_format" in r.text:
        body.pop("response_format")  # some models don't support JSON mode; the prompt still asks for JSON
        r = await client.post(url, headers=headers, json=body, timeout=60)
    if r.status_code == 429:
        raise RateLimited("groq 429")
    if r.status_code >= 400:
        raise LLMError(f"groq {r.status_code}: {r.text[:200]}")
    j = r.json()
    return LLMReply(j["choices"][0]["message"]["content"], f"groq/{settings.groq_model}",
                    j.get("usage", {}).get("total_tokens", 0))


@retry(retry=retry_if_exception(_retryable), stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=20), reraise=True)
async def _gemini(client: httpx.AsyncClient, system: str, user: str) -> LLMReply:
    if not settings.gemini_api_key:
        raise LLMError("GEMINI_API_KEY not set")
    r = await client.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent",
        headers={"x-goog-api-key": settings.gemini_api_key},
        json={"systemInstruction": {"parts": [{"text": system}]},
              "contents": [{"role": "user", "parts": [{"text": user}]}],
              "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}},
        timeout=60,
    )
    if r.status_code == 429:
        raise RateLimited("gemini 429")
    if r.status_code >= 400:
        raise LLMError(f"gemini {r.status_code}: {r.text[:200]}")
    j = r.json()
    text = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
    return LLMReply(text, f"gemini/{settings.gemini_model}", j.get("usageMetadata", {}).get("totalTokenCount", 0))


async def _mock(client: httpx.AsyncClient, system: str, user: str) -> LLMReply:
    """Offline stand-in for tests and local demos without keys. Clearly labelled in the output."""
    ids = re.findall(r"^\[(S\d)\] \w+ \((?:browser|http)", user, re.M)
    fit = "moderate" if len(ids) >= 3 else "unknown"
    body = {
        "fit": fit, "confidence": 0.9, "summary": "Mock verdict (no LLM key configured).",
        "likely_data_assets": ["(mock)"],
        "evidence": [{"claim": "signal present", "signal": s} for s in ids[:3]],
        "counter_evidence": [{"claim": "mock run", "signal": ids[-1]}] if ids else [],
        "risks": ["mock provider"], "follow_up_question": "(mock) What data do you own?", "contact_role": "CTO",
        "scores": {"vertical": 3, "data_depth": 3, "rights": 3, "openness": 3, "reachability": 3},
    }
    return LLMReply(json.dumps(body), "mock", 0)


PROVIDERS = {"groq": _groq, "gemini": _gemini, "mock": _mock}


def _parse(text: str) -> Verdict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise LLMError("no JSON object in reply")
    return Verdict.model_validate(json.loads(m.group(0)))


@dataclass
class JudgeResult:
    verdict: Verdict
    llm_confidence: float
    cap: float
    model: str
    tokens: int
    calls: int


async def judge(client: httpx.AsyncClient, name: str, website: str | None, results: list[dict],
                prompt_version: str | None = None) -> JudgeResult:
    """Tries each provider in order; a rate limit or bad JSON moves on to the next one.
    Raises LLMError only if every provider fails (the row is then marked pending_llm)."""
    pv = prompt_version or settings.prompt_version
    system = PROMPTS[pv].format(fit=FIT_DEFINITION)
    user, ok_ids = evidence_pack(name, website, results)
    if len(ok_ids) < 2:
        # Not enough evidence to judge: don't spend free-tier LLM quota on a guess.
        failed = [f"{r['source']}: {r.get('error')}" for r in results if not r["ok"]][:4]
        v = Verdict(fit="unknown", confidence=0.0, summary="Too few signals succeeded to judge this company.",
                    risks=["Too few signals succeeded to judge."] + failed,
                    follow_up_question=f"What is {name}'s official website, and what does the company sell?",
                    contact_role="")
        return JudgeResult(v, 0.0, CAP_BY_SIGNALS[len(ok_ids)], "rule: too few signals", 0, 0)
    errors, calls, tokens = [], 0, 0
    for name_p in settings.llm_providers:
        fn = PROVIDERS.get(name_p)
        if not fn:
            continue
        for attempt in range(2):  # second attempt only for invalid JSON
            try:
                calls += 1
                reply = await fn(client, system, user if attempt == 0 else user + "\n\nReturn valid JSON only.")
                tokens += reply.tokens
                v, llm_conf, cap = ground(_parse(reply.text), ok_ids)
                return JudgeResult(v, llm_conf, cap, reply.model, tokens, calls)
            except (ValidationError, json.JSONDecodeError, LLMError) as e:
                errors.append(f"{name_p}: {str(e)[:160]}")
                if isinstance(e, LLMError) and not str(e).startswith("no JSON"):
                    break  # provider-level failure: go to next provider
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name_p}: {type(e).__name__}: {str(e)[:160]}")
                break
    raise LLMError("; ".join(errors) or "no LLM provider configured")

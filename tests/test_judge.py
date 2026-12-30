import json

import pytest

from app import judge as J


def _v(**kw):
    base = {"fit": "strong", "confidence": 0.95, "summary": "s", "likely_data_assets": ["x"],
            "evidence": [{"claim": "a", "signal": "S1"}, {"claim": "b", "signal": "S4"}],
            "counter_evidence": [{"claim": "c", "signal": "S2"}], "risks": [], "follow_up_question": "q"}
    base.update(kw)
    return J.Verdict.model_validate(base)


def test_claims_citing_failed_or_unknown_signals_are_dropped():
    v, _, _ = J.ground(_v(evidence=[{"claim": "real", "signal": "S1"}, {"claim": "made up", "signal": "S9"},
                                    {"claim": "from failed signal", "signal": "S2"}]), ok_ids={"S1", "S4", "S3"})
    assert [c.claim for c in v.evidence] == ["real"]
    assert v.counter_evidence == []  # S2 failed


def test_confidence_is_capped_by_evidence_coverage():
    v, llm, cap = J.ground(_v(), ok_ids={"S1", "S2", "S4"})
    assert llm == 0.95 and cap == 0.65 and v.confidence == 0.65


def test_single_cited_source_is_a_hunch():
    v, _, cap = J.ground(_v(evidence=[{"claim": "a", "signal": "S1"}], counter_evidence=[]),
                         ok_ids={"S1", "S2", "S3", "S4", "S5"})
    assert cap == 0.45 and v.confidence == 0.45


def test_fewer_than_two_signals_forces_unknown():
    v, _, _ = J.ground(_v(), ok_ids={"S1"})
    assert v.fit == "unknown" and v.confidence <= 0.3


def test_scores_are_clamped_and_unknown_keys_dropped():
    v = _v(scores={"vertical": 9, "rights": "2", "data_depth": None, "made_up": 4})
    assert v.scores == {"vertical": 5, "rights": 2}


def test_strong_label_contradicting_its_scores_is_trusted_less():
    v, _, cap = J.ground(_v(scores={"vertical": 2, "data_depth": 4, "rights": 4}), ok_ids={"S1", "S2", "S3", "S4", "S5"})
    assert cap == 0.5 and v.confidence == 0.5
    assert v.risks[0].startswith("Fit label is stronger")


def test_signal_ids_are_normalized():
    v = _v(evidence=[{"claim": "a", "signal": "[s3] knowledge"}])
    assert v.evidence[0].signal == "S3"


def test_evidence_pack_marks_failed_signals():
    text, ok = J.evidence_pack("Acme", "https://acme.com", [
        {"source": "homepage", "method": "browser", "ok": True, "url": "https://acme.com", "data": {"title": "Acme"}},
        {"source": "careers", "method": "browser", "ok": False, "url": None, "data": {}, "error": "HTTP 404"},
    ])
    assert ok == {"S1"}
    assert "[S2] careers: FAILED" in text and "do not cite" in text


@pytest.mark.asyncio
async def test_falls_back_to_next_provider_on_rate_limit(monkeypatch):
    calls = []

    async def limited(client, system, user):
        calls.append("groq")
        raise J.RateLimited("429")

    async def ok(client, system, user):
        calls.append("gemini")
        return J.LLMReply(json.dumps(_v().model_dump()), "gemini/test", 10)

    monkeypatch.setitem(J.PROVIDERS, "groq", limited)
    monkeypatch.setitem(J.PROVIDERS, "gemini", ok)
    monkeypatch.setattr(J.settings, "llm_providers", ["groq", "gemini"])
    rows = [{"source": s, "method": "http", "ok": True, "url": None, "data": {}} for s in ("homepage", "news", "careers")]
    res = await J.judge(None, "Acme", None, rows)
    assert calls == ["groq", "gemini"] and res.model == "gemini/test"


@pytest.mark.asyncio
async def test_all_providers_failing_raises_llm_error(monkeypatch):
    async def bad(client, system, user):
        raise J.RateLimited("429")

    monkeypatch.setitem(J.PROVIDERS, "groq", bad)
    monkeypatch.setattr(J.settings, "llm_providers", ["groq"])
    rows = [{"source": s, "method": "http", "ok": True, "url": None, "data": {}} for s in ("homepage", "news")]
    with pytest.raises(J.LLMError):
        await J.judge(None, "Acme", None, rows)


@pytest.mark.asyncio
async def test_too_few_signals_skips_the_llm(monkeypatch):
    async def must_not_be_called(*a):
        raise AssertionError("LLM called")

    monkeypatch.setitem(J.PROVIDERS, "groq", must_not_be_called)
    monkeypatch.setattr(J.settings, "llm_providers", ["groq"])
    rows = [{"source": "news", "method": "http", "ok": True, "url": None, "data": {}},
            {"source": "homepage", "method": "browser", "ok": False, "url": None, "data": {}, "error": "HTTP 404"}]
    res = await J.judge(None, "Acme", None, rows)
    assert res.verdict.fit == "unknown" and res.calls == 0 and res.model.startswith("rule")

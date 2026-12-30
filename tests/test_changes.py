from app.changes import detect_changes


def _s(ok=True, **data):
    return {"ok": ok, "data": data}


def test_first_run():
    assert detect_changes({}, {"news": _s()}) == ["first run"]


def test_detects_jobs_news_and_fit_changes():
    prev = {"careers": _s(job_count=4), "news": _s(headlines=[{"title": "Old"}]), "homepage": _s(title="A")}
    now = {"careers": _s(job_count=9), "news": _s(headlines=[{"title": "Acme raises Series B"}, {"title": "Old"}]),
           "homepage": _s(title="A")}
    out = detect_changes(prev, now, "moderate", "strong")
    assert "open roles 4 → 9" in out
    assert any(x.startswith("1 new headline") for x in out)
    assert "fit moderate → strong" in out


def test_no_change():
    s = {"careers": _s(job_count=3), "homepage": _s(title="A")}
    assert detect_changes(s, s) == ["no material change"]

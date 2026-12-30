"""HTTP signals against recorded-style fake responses (httpx.MockTransport), so CI needs no network."""

import httpx

from app.signals import web


def handler(req: httpx.Request) -> httpx.Response:
    u = str(req.url)
    if "w/api.php" in u and "list=search" in u:
        return httpx.Response(200, json={"query": {"search": [{"title": "Khatabook"}]}})
    if "page/summary/Khatabook" in u:
        return httpx.Response(200, json={"extract": "Khatabook is an Indian fintech company founded in 2018.",
                                         "wikibase_item": "Q1", "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Khatabook"}}})
    if "EntityData/Q1.json" in u:
        claims = {
            "P856": [{"mainsnak": {"datavalue": {"value": "https://khatabook.com"}}}],
            "P571": [{"mainsnak": {"datavalue": {"value": {"time": "+2018-01-01T00:00:00Z"}}}}],
            "P1128": [{"mainsnak": {"datavalue": {"value": {"amount": "+600"}}}}],
            "P452": [{"mainsnak": {"datavalue": {"value": {"id": "Q2"}}}}],
        }
        return httpx.Response(200, json={"entities": {"Q1": {"claims": claims}}})
    if "wbgetentities" in u:
        return httpx.Response(200, json={"entities": {"Q2": {"labels": {"en": {"value": "financial technology"}}}}})
    if "hn.algolia.com" in u:
        return httpx.Response(200, json={"hits": [
            {"title": "Show HN: something", "url": "https://khatabook.com/blog", "points": 40, "objectID": "1", "created_at": "2026-05-01"},
            {"title": "Other", "url": "https://x.com", "points": 900, "objectID": "2"}]})
    if "api.github.com/users/khatabook/repos" in u:
        return httpx.Response(200, json=[{"name": "a", "language": "Kotlin", "stargazers_count": 10},
                                         {"name": "b", "language": "Go", "stargazers_count": 5}])
    if "api.github.com/users/khatabook" in u:
        return httpx.Response(200, json={"public_repos": 12, "followers": 50})
    return httpx.Response(404)


def client():
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_knowledge_reads_wikipedia_and_wikidata():
    async with client() as c:
        r = await web.knowledge(c, "Khatabook", "https://khatabook.com")
    assert r.ok and r.data["founded_year"] == 2018 and r.data["employees"] == 600
    assert r.data["industry"] == ["financial technology"]


async def test_knowledge_rejects_a_different_company_with_the_same_name():
    async with client() as c:
        r = await web.knowledge(c, "Khatabook", "https://some-other-khatabook.in")
    assert not r.ok


async def test_hn_keeps_only_matching_stories():
    async with client() as c:
        r = await web.hacker_news(c, "Khatabook", "khatabook.com")
    assert r.data["stories_last_2y"] == 1


async def test_github_from_site_link_and_missing_link():
    async with client() as c:
        r = await web.github(c, "https://github.com/khatabook")
        none = await web.github(c, None)
    assert r.ok and r.data["total_stars"] == 15 and r.data["top_languages"] == ["Kotlin", "Go"]
    assert not none.ok


async def test_a_guessed_website_must_name_the_company():
    def site(req):
        if req.url.host == "acmehealth.com":
            return httpx.Response(200, text="<title>This domain is for sale</title>")
        if req.url.host == "acmehealth.in":
            return httpx.Response(200, text="<title>Acme Health | Clinic software</title>")
        raise httpx.ConnectError("no such host")

    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as c:
        assert await web.resolve_website(c, "Acme Health Pvt Ltd") == "https://acmehealth.in"
        assert await web.resolve_website(c, "Nobody Here") is None


async def test_an_article_about_a_rival_is_not_this_company():
    def wiki(req):
        if "list=search" in str(req.url):
            return httpx.Response(200, json={"query": {"search": [{"title": "Rivalbook"}]}})
        return httpx.Response(200, json={"extract": "Rivalbook is a company that competes with Khatabook."})

    async with httpx.AsyncClient(transport=httpx.MockTransport(wiki)) as c:
        assert not (await web.knowledge(c, "Khatabook", None)).ok

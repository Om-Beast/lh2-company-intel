"""Reading a company's own terms, and following robots.txt."""

import httpx

from app.signals.browser import Browser, data_clauses

TERMS = """Welcome to Acme and thank you for using our service today.
Customers retain ownership of all records they upload to the platform.
Our office is open from nine to six on working days of the week.
You grant us a licence to use aggregated and anonymised data to improve our models.
We do not sell personal information to anyone."""


def test_only_sentences_about_data_rights_are_kept_in_page_order():
    out = data_clauses(TERMS)
    assert [c.split()[0] for c in out] == ["Customers", "You", "We"]


def test_both_ways_of_saying_who_owns_the_records_are_found():
    a, b = "Hospitals own all patient records kept in the software.", "The company owns the reports created in its laboratories."
    assert data_clauses(f"{a} {b}") == [a, b]


def test_a_page_without_data_clauses_gives_nothing():
    assert data_clauses("Welcome to Acme. " * 20) == []


async def test_robots_txt_is_followed_and_a_missing_one_means_yes():
    def site(req):
        if req.url.host == "closed.com":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        if req.url.host == "html.com":
            return httpx.Response(200, text="<!doctype html><html>not a robots file</html>")
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(site)) as c:
        b = Browser()
        assert not await b.allowed(c, "https://closed.com/private/x")
        assert await b.allowed(c, "https://closed.com/careers")
        assert await b.allowed(c, "https://html.com/") and await b.allowed(c, "https://none.com/")

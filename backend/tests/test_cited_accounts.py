"""An account a page only links to or writes in its text is cited, not the site's."""
from __future__ import annotations

import pytest

from services import sources
from services.extractor import extract_all, finalize
from tests.category_cases import found

# category, the field that holds the account, a page that only cites it
_CITED = [
    ("job_boards", "slug", '<p>Voir <a href="https://boards.greenhouse.io/bigcorp/jobs/123">leurs offres</a></p>'),
    ("job_boards", "slug", '<p><a href="https://jobs.lever.co/othercorp">Lever</a></p>'),
    ("bug_bounty_programs", "handle", '<p>Le programme de <a href="https://hackerone.com/bigcorp">BigCorp</a></p>'),
    ("bug_bounty_programs", "handle", "<p>Lire https://hackerone.com/bigcorp dans un commentaire</p>"),
    ("status_pages", "slug", '<p><a href="https://bigcorp.statuspage.io/">la panne</a></p>'),
    ("payment_processors", "merchant_id", '<p><a href="https://bigshop.myshopify.com/">une boutique</a></p>'),
    ("email_marketing", "account_id",
     '<p><a href="https://other.us5.list-manage.com/subscribe?u=fff0123456789abcdef01&id=1">sa lettre</a></p>'),
    ("email_marketing", "account_id",
     '<pre>&lt;script src="//js.hs-scripts.com/1234567.js"&gt;&lt;/script&gt;</pre>'),
    ("baas_configs", "resource_id", '<pre>authDomain: "your-project-id.firebaseapp.com"</pre>'),
]


@pytest.mark.parametrize("category,field,html", _CITED)
def test_an_account_the_page_only_cites_is_marked_cited(category, field, html):
    items = [i for i in found(category, html, domain="blog.example") if i.get(field)]
    assert items and all(i.get("cited") is True for i in items)


@pytest.mark.parametrize("category,field,html", [
    ("job_boards", "slug", '<iframe src="https://boards.greenhouse.io/embed/job_board?for=x"></iframe>'
                           '<a href="https://boards.greenhouse.io/acme">nos offres</a>'),
    ("email_marketing", "account_id",
     '<form action="https://acme.us9.list-manage.com/subscribe/post?u=abcdef0123456789abcd&id=2"></form>'),
    ("email_marketing", "account_id", '<script src="//js.hs-scripts.com/1234567.js"></script>'),
    ("payment_processors", "merchant_id", '<script>Shopify.shop = "other-store.myshopify.com";</script>'),
    ("bug_bounty_programs", "handle", '<p><a href="https://hackerone.com/acme">Notre programme</a></p>'),
    # The official button of Gumroad is a link, made a checkout by its script.
    ("payment_processors", "merchant_id",
     '<script src="https://gumroad.com/js/gumroad.js"></script><a class="gumroad-button" href="https://chef.gumroad.com/l/x">Acheter</a>'),
])
def test_an_account_in_a_script_a_form_or_named_after_the_site_is_its_own(category, field, html):
    items = [i for i in found(category, html, domain="acme.example") if i.get(field)]
    assert items and not any(i.get("cited") for i in items)


def test_a_short_name_identical_to_the_site_is_its_own():
    items = found("job_boards", '<a href="https://jobs.lever.co/3m">Carrières</a>', domain="3m.example")
    assert [i["slug"] for i in items] == ["3m"] and not items[0].get("cited")


def test_one_page_that_does_more_than_cite_settles_it():
    pages = [{"url": "https://www.blog.example/a", "timestamp": "20200115000000", "response_headers": None,
              "html": '<p><a href="https://hackerone.com/bigcorp">BigCorp</a></p>'},
             {"url": "https://www.blog.example/b", "timestamp": "20200215000000", "response_headers": None,
              "html": '<iframe src="https://hackerone.com/bigcorp/embedded_submissions/new"></iframe>'}]
    [item] = extract_all(pages, "blog.example")["bug_bounty_programs"]
    assert "cited" not in item


@pytest.mark.parametrize("wayback,commoncrawl,cited", [
    ('<p><a href="https://hackerone.com/bigcorp">BigCorp</a></p>',
     '<iframe src="https://hackerone.com/bigcorp/embedded_submissions/new"></iframe>', None),
    ('<iframe src="https://hackerone.com/bigcorp/embedded_submissions/new"></iframe>',
     '<p><a href="https://hackerone.com/bigcorp">BigCorp</a></p>', None),
    ('<p><a href="https://hackerone.com/bigcorp">BigCorp</a></p>',
     '<p><a href="https://hackerone.com/bigcorp">BigCorp</a></p>', True),
])
def test_two_archives_settle_it_as_one_would(wayback, commoncrawl, cited):
    def side(html):
        accum = finalize.new_accum()
        finalize.process_page({"timestamp": "20150101000000", "url": "https://www.blog.example/", "html": html},
                              "blog.example", accum, None)
        return accum
    [item] = finalize.finalize_accum(sources.merge_accums(side(wayback), side(commoncrawl)))["bug_bounty_programs"]
    assert item.get("cited") is cited

"""CMS signals the foreign-link rule lost, and must count again.

Dropping navigation links to other hosts (36991e9) also dropped the
target's own signals: the stock Joomla generator was never parsed ("Joomla!
- Open Source Content Management"), so a joomla.org "Powered by" link was
the only signal and it went; a "Propulsé par Drupal" footer went the same
way; and links that are the target's under another name (a Photon proxy
URL carrying the target's path, a host written with a trailing dot, the
target's own WP Engine or wordpress.com install) stopped counting.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import extract_all


def _techs(html, head=""):
    page = f"<html><head>{head}</head><body>{html}</body></html>"
    res = extract_all([{"html": page, "url": "https://acme.fr/", "timestamp": "20220101000000"}], "acme.fr")
    return {t["technology"]: t.get("version") for t in res["technologies"]}


def test_the_stock_joomla_generator_names_joomla():
    assert "Joomla" in _techs("x", '<meta name="generator" content="Joomla! - Open Source Content Management">')
    assert "Joomla" in _techs("x", '<meta name="generator" content="Joomla! 1.5 - Open Source Content Management">')


def test_a_version_of_one_page_is_not_given_to_the_whole_period():
    """The first page read gave its version to every month the technology was
    seen: Elementor 3.10.0 from 2019 to 2021, when 2021 showed 3.12.1."""
    pages = [{"html": f'<html><head><meta name="generator" content="Elementor {v}"></head></html>', "url": "https://acme.example/",
              "timestamp": ts} for v, ts in (("3.12.1", "20210501000000"), ("3.10.0", "20190301000000"))]
    res = extract_all(pages, "acme.example")
    assert [t.get("version") for t in res["technologies"] if t["technology"] == "Elementor"] == [None]
    assert {(c["version"], c["first_seen"], c["last_seen"]) for c in res["cms_components"]} == {
        ("3.12.1", "2021-05", "2021-05"), ("3.10.0", "2019-03", "2019-03")}


def test_the_slogan_of_a_plugin_is_not_a_list_of_technologies():
    head = ('<meta name="generator" content="Powered by Slider Revolution 6.5.8 - responsive, Mobile-Friendly Slider '
            'Plugin for WordPress with comfortable drag and drop interface.">'
            '<meta name="generator" content="Powered by WPBakery Page Builder - drag and drop page builder for WordPress.">')
    assert set(_techs("x", head)) == {"Slider Revolution", "WPBakery Page Builder"}


@pytest.mark.parametrize("html", [
    '<a href="/services/creation-site-joomla/">Joomla</a><a href="/blog/drupal-ou-wordpress/">Drupal ?</a>',
    '<i class="fab fa-joomla"></i><i class="fab fa-drupal"></i>',
    '<script src="/js/preact.min.js"></script>',
])
def test_a_word_in_an_address_or_an_icon_names_no_cms(html):
    assert not {"Joomla", "Drupal", "React"} & set(_techs(html))


@pytest.mark.parametrize("html, tech", [
    ('<script type="application/json" class="joomla-script-options new">{}</script>', "Joomla"),
    ('<script src="/media/jui/js/jquery.min.js"></script>', "Joomla"),
    ('<img src="/sites/default/files/logo.png">', "Drupal"),
    ('<body class="html not-front drupal-page">', "Drupal"),
    ('<script src="/js/react.min.js"></script>', "React"),
])
def test_the_cms_s_own_marks_still_name_it(html, tech):
    assert tech in _techs(html)


@pytest.mark.parametrize("html, tech", [
    ('<div id="footer">Powered by <a href="https://www.joomla.org">Joomla!</a>. Valid XHTML.</div>', "Joomla"),
    ('<footer><span>Propulsé par <a href="https://www.drupal.org">Drupal</a></span></footer>', "Drupal"),
    ('<a href="https://i0.wp.com/acme.fr/wp-content/uploads/a.jpg"><img src="data:x"></a>', "WordPress"),
    ('<a href="https://acme.fr.:443/wp-content/uploads/a.pdf">A</a>', "WordPress"),
    ('<a href="https://acme.wpengine.com/wp-content/uploads/a.pdf">A</a>', "WordPress"),
])
def test_the_targets_own_links_count(html, tech):
    assert tech in _techs(html)


@pytest.mark.parametrize("html", [
    '<a href="https://blog.other.com/wp-content/uploads/x.pdf">PDF</a>',
    '<p>Annuaire : <a href="https://www.joomla.org">Joomla</a>, un CMS libre.</p>',
    '<li><a href="https://www.drupal.org/project/views">Views</a></li>',
    '<a href="https://i0.wp.com/other.com/wp-content/a.jpg">x</a>',
    '<a href="https://acmeinc.wpengine.com/wp-content/a.pdf">x</a>',
    '<a href="https://www.univ.example/sites/default/files/rapport.pdf">PDF</a>',
    '<img src="https://www.mairie.example/sites/default/files/logo.png">',
    '<a href="https://www.club.example/components/com_content/article.php">x</a>',
])
def test_other_sites_still_do_not_count(html):
    t = _techs(html)
    assert not ({"WordPress", "Joomla", "Drupal"} & set(t))

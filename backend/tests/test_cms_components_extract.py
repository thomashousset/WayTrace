"""cms_components: CMS plugins, themes and modules, with their version."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values

_WORDPRESS = ('<link rel="stylesheet" href="/wp-content/plugins/contact-form-7/includes/css/styles.css?ver=5.1.6">'
              '<script src="/wp-content/plugins/revslider/public/assets/js/rs6.min.js?ver=6.2.2"></script>'
              '<script src="/wp-includes/js/wp-emoji-release.min.js?ver=5.4.1"></script>'
              '<link href="/wp-content/themes/Divi/style.css?ver=5.4.1" rel="stylesheet">'
              '<!-- This site is optimized with the Yoast SEO plugin v14.9 - https://yoast.com/wordpress/plugins/seo/ -->')


def test_wordpress_core_plugins_theme_and_a_signed_comment():
    assert set(values("cms_components", _WORDPRESS)) == {
        "wordpress core wordpress 5.4.1", "wordpress plugin contact-form-7 5.1.6", "wordpress plugin revslider 6.2.2",
        "wordpress theme Divi", "wordpress plugin Yoast SEO 14.9"}


def test_a_component_with_the_core_s_version_gets_none():
    divi, = [i for i in found("cms_components", _WORDPRESS) if i["slug"] == "Divi"]
    assert divi["version"] == "" and divi["kind"] == "theme" and divi["cms"] == "wordpress"


@pytest.mark.parametrize("html,expected", [
    ('<script src="/components/com_virtuemart/assets/js/vm.js"></script>', "joomla extension com_virtuemart"),
    ('<link href="/sites/all/modules/views/css/views.css?q1w2e3" rel="stylesheet">', "drupal module views"),
    ('<script src="/typo3conf/ext/powermail/Resources/Public/JavaScript/Powermail.min.js"></script>',
     "typo3 extension powermail"),
    ('<link href="/static/version1612/frontend/Smartwave/porto/fr_FR/css/styles.css" rel="stylesheet">',
     "magento theme Smartwave/porto"),
    ('<link href="/plugins/auto/sarkaspip/v4.1.0/css/habillage.css" rel="stylesheet">', "spip plugin sarkaspip 4.1.0"),
])
def test_other_cms(html, expected):
    assert values("cms_components", html) == [expected]


def test_each_version_is_its_own_finding():
    page = ('<script src="/wp-content/plugins/revslider/rs.js?ver=4.1.4"></script>'
            '<script src="/wp-content/plugins/revslider/rs.js?ver=6.2.2"></script>')
    assert sorted(values("cms_components", page)) == ["wordpress plugin revslider 4.1.4", "wordpress plugin revslider 6.2.2"]


@pytest.mark.parametrize("html", [
    '<a href="/blog/best-wp-content-plugins/">x</a><script src="/modules/app.js"></script>',
    "<p>We use WordPress plugins and Drupal modules.</p>",
    '<a href="/components/">components</a>',
    '<script src="/typo3conf/ext/"></script>',
    "<!-- Yoast is great -->",
])
def test_no_component_without_a_cms_path(html):
    assert values("cms_components", html) == []


@pytest.mark.parametrize("ver", ["1732813633", "20190507", "5f8d0c1ab2"])
def test_the_time_a_cache_was_emptied_is_no_version(ver):
    html = f'<link href="/wp-content/themes/hello-elementor/style.css?ver={ver}" rel="stylesheet">'
    assert values("cms_components", html) == ["wordpress theme hello-elementor"]

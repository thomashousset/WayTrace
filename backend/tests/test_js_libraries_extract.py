"""js_libraries: library and version, from where the version is written."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


def test_cdn_filename_query_and_attribute():
    page = ('<script src="https://ajax.googleapis.com/ajax/libs/jquery/1.7.2/jquery.min.js"></script>'
            '<script src="/js/bootstrap-3.3.7.min.js"></script>'
            '<script src="https://cdn.jsdelivr.net/npm/vue@2.6.14/dist/vue.min.js"></script>'
            '<script src="/wp-includes/js/jquery/jquery.min.js?ver=3.5.1"></script>'
            '<app-root ng-version="12.2.3"></app-root>')
    items = {i["value"]: i for i in found("js_libraries", page)}
    assert set(items) == {"jquery@1.7.2", "bootstrap@3.3.7", "vue@2.6.14", "jquery@3.5.1", "angular@12.2.3"}
    assert items["jquery@1.7.2"]["source"] == "cdn" and items["jquery@1.7.2"]["host"] == "ajax.googleapis.com"
    assert items["bootstrap@3.3.7"]["source"] == "filename"
    assert items["jquery@3.5.1"]["source"] == "query"
    assert items["angular@12.2.3"]["source"] == "attribute"


@pytest.mark.parametrize("html,expected", [
    ('<script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>', "jquery@3.6.0"),
    ('<script src="https://code.jquery.com/ui/1.12.1/jquery-ui.min.js"></script>', "jquery-ui@1.12.1"),
    ('<link rel="stylesheet" href="https://maxcdn.bootstrapcdn.com/bootstrap/3.3.7/css/bootstrap.min.css">', "bootstrap@3.3.7"),
    # The name of the package, whatever the CDN calls it.
    ('<script src="https://cdnjs.cloudflare.com/ajax/libs/lodash.js/4.17.15/lodash.min.js"></script>', "lodash@4.17.15"),
    ('<script src="https://cdnjs.cloudflare.com/ajax/libs/jqueryui/1.12.1/jquery-ui.min.js"></script>', "jquery-ui@1.12.1"),
    ('<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/twitter-bootstrap/4.5.0/css/bootstrap.min.css">',
     "bootstrap@4.5.0"),
    ('<script src="https://cdnjs.cloudflare.com/ajax/libs/moment.js/2.29.1/moment.min.js"></script>', "moment@2.29.1"),
    ('<script src="/js/angular-1.5.8.min.js"></script>', "angularjs@1.5.8"),
    ("<script>/*! jQuery v1.11.3 | (c) 2005, 2015 jQuery Foundation */</script>", "jquery@1.11.3"),
])
def test_one_library(html, expected):
    assert values("js_libraries", html) == [expected]


@pytest.mark.parametrize("html", [
    '<script src="/js/app.3.2.1.js"></script><script src="/js/jquery.min.js"></script>',
    '<a href="/docs/vue-2.0-migration">m</a>',
    "<p>We moved to jQuery 3.5 last year.</p>",
    '<link rel="stylesheet" href="/css/site-2.1.css">',
    '<script src="/js/main.js?ver=5.4.1"></script>',
])
def test_no_version_no_known_library_no_finding(html):
    assert values("js_libraries", html) == []

"""error_messages: the error pages a server showed, and errors only quoted."""
from __future__ import annotations

import pytest

from tests.category_cases import found


@pytest.mark.parametrize("html,kinds", [
    ("<b>Warning</b>:  mysql_connect() [<a href='function.mysql-connect'>function.mysql-connect</a>]: Access denied "
     "for user 'acme_prod'@'10.0.3.12' (using password: YES) in <b>/home/acmeweb/public_html/inc/db.php</b> on line "
     "<b>12</b><br />", {"php", "mysql"}),
    ("Fatal error: Uncaught Error: Call to undefined function foo() in /var/www/html/index.php on line 3", {"php"}),
    ("java.lang.NullPointerException\n\tat com.acme.shop.CartServlet.doGet(CartServlet.java:88)", {"java"}),
    ("<h1>Server Error in '/shop' Application.</h1> ... Version Information:&nbsp;Microsoft .NET Framework "
     "Version:4.0.30319; ASP.NET Version:4.7.3282.0", {"dotnet"}),
    ('Traceback (most recent call last):\n  File "/srv/app/views.py", line 42, in index', {"python"}),
    ("ORA-00933: SQL command not properly ended", {"oracle"}),
    ("<h3>Apache Tomcat/7.0.52 - Error report</h3>", {"tomcat"}),
    ("<p>You have an error in your SQL syntax; check the manual that corresponds to your MySQL server version for "
     "the right syntax</p>", {"mysql"}),
    ("<div>SQLSTATE[HY000] [2002] Connection refused</div>", {"sqlstate"}),
    ("<p>Microsoft VBScript runtime </font> <font face=Arial size=2>error '800a000d'</p>", {"asp_classic"}),
    ("<pre>goroutine 1 [running]:\nmain.main()</pre>", {"go"}),
])
def test_an_error_page_is_found_by_its_family(html, kinds):
    assert {i["kind"] for i in found("error_messages", html)} == kinds


def test_what_the_message_gives_away_is_kept():
    items = {i["kind"]: i for i in found("error_messages",
             "<b>Warning</b>: mysql_connect(): Access denied for user 'acme_prod'@'10.0.3.12' (using password: YES) "
             "in <b>/home/acmeweb/public_html/inc/db.php</b> on line <b>12</b>")}
    assert items["php"]["file"] == "/home/acmeweb/public_html/inc/db.php" and items["php"]["line"] == "12"
    assert items["mysql"]["db_user"] == "acme_prod" and items["mysql"]["db_host"] == "10.0.3.12"
    assert all(i["rendering"] == "rendered" and i["leak"] for i in items.values())
    tomcat, = found("error_messages", "<h3>Apache Tomcat/7.0.52 - Error report</h3>")
    assert tomcat["product_version"] == "7.0.52"


def test_a_quoted_error_is_no_leak_unless_it_names_the_target():
    quoted, = found("error_messages", "<pre>Fatal error: Call to undefined function x() in /var/www/html/a.php on "
                                      "line 3</pre>")
    assert quoted["rendering"] == "quoted" and quoted["leak"] is False
    ours, = found("error_messages", "<pre>Fatal error: Call to undefined function x() in /home/example/www/a.php on "
                                    "line 3</pre>")
    assert ours["leak"] is True


def test_a_banner_repeated_on_many_pages_is_one_finding():
    page = "<p>x</p>".join(["ORA-12541: TNS:no listener"] * 4)
    item, = found("error_messages", page)
    assert item["occurrences"] == 1          # captures, not banners


@pytest.mark.parametrize("html", [
    "Our online store is back on line with new prices. No exception.",
    "Warning: this product contains nuts. Read the notice on line 3 of the label.",
    "<p>Traceback is a word; so is Exception and ORA without digits.</p>",
    "<p>java.lang is a package. Read about exceptions.</p>",
    "<p>Tomcat is a web server; we run Apache Tomcat version 9.</p>",
    "<p>The error occurred in the morning.</p>",
])
def test_prose_about_errors_is_not_an_error(html):
    assert found("error_messages", html) == []


_W = "<!DOCTYPE html><html><head><title>%s</title></head><body>%s</body></html>"


def _levels(html: str) -> list[tuple[str, bool]]:
    return sorted((i["kind"], i["leak"]) for i in found("error_messages", html, domain="acme-shop.example"))


@pytest.mark.parametrize("html", [
    # the page of a server or a framework that failed
    _W % ("Action Controller: Exception caught", "<h1>\n  ActiveRecord::StatementInvalid\n    in PostsController#show\n"
          "</h1><h2>PG::ConnectionBad: could not connect to server</h2><p><code>Rails.root: /home/deploy/acme</code></p>"),
    _W % ("Action Controller: Exception caught", "<h1>\n  ActiveRecord::RecordNotFound\n    in PostsController#show\n"
          "</h1><pre>Couldn't find Post with ID=1</pre><p><code>RAILS_ROOT: /home/deploy/acme</code></p>"),
    "<html><head><title>An exception occurred in driver: SQLSTATE[HY000] [2002] Connection refused</title></head><body>"
    '<div class="exception-summary"><h1 class="break-long-words exception-message">An exception occurred in driver: '
    "SQLSTATE[HY000] [2002] Connection refused</h1></div></body></html>",
    _W % ("Whoops! There was an error.", "<div class=\"exc-message\"><span>SQLSTATE[HY000] [1045] Access denied for "
          "user 'forge'@'localhost' (using password: NO)</span></div>"),
    "<html><head><title>Incorrect syntax near 'a'.</title></head><body><H1>Server Error in '/' Application.<hr></H1>"
    "<h2> <i>Incorrect syntax near 'a'.</i> </h2></body></html>",
    _W % ("Apache Tomcat/7.0.52 - Error report", "<h1>HTTP Status 500 - </h1><pre>java.lang.NullPointerException\n"
          "\tat com.acme.shop.CartServlet.doGet(CartServlet.java:88)</pre>"),
    _W % ("x", "<pre>MOD_PYTHON ERROR\n\nTraceback (most recent call last):\n\n  File \"/usr/lib/python2.7/mod_python/"
          "importer.py\", line 1537, in HandlerDispatch</pre>"),
    # an error of the site itself, on any page
    "<p>Could not connect: Access denied for user 'acme'@'10.0.3.12' (using password: YES)</p>",
    _W % ("Acme", '<b>Warning</b>:  include(x): failed in <b>/home/acme/www/x.php</b> on line <b>2</b>'
          '<article class="post"><div class="entry-content"><p>Hello</p></div></article>'),
    _W % ("Acme", '<div id="main">Warning: include(x): failed to open stream in /home/web12/www/x.php on line 2'
          '<article class="post"><p>Hello</p></article></div>'),
    "<table><tr><td>java.sql.SQLException: ORA-00942: table or view does not exist</td></tr></table>",
    # xdebug writes the line in italics
    "<br />\n<font size='1'><table class='xdebug-error'><tr><th>( ! ) Warning: include(a.php): failed to open stream: "
    "No such file or directory in C:\\wamp64\\www\\acme\\x.php on line <i>3</i></th></tr></table></font>",
    # a class of a theme is no block of Sphinx
    _W % ("Acme", '<div class="highlight-box">Promo</div><div id="error"><p class="wpdberror"><strong>WordPress database '
          "error:</strong> [Table 'acme_wp.wp_options' doesn't exist]<br /><code>SELECT option_name FROM wp_options"
          "</code></p></div>"),
    # a comparison of a script opens no quotation
    *(f"<script>{js}</script><b>Warning</b>: include(inc/menu.php): failed to open stream: No such file or directory"
      " in <b>/var/www/html/index.php</b> on line <b>12</b>" for js in ("for(var i=0;i<q.length;i++){}", "if(a<tt){b()}")),
])
def test_the_page_of_a_failure_shows_its_own_error(html):
    levels = _levels(html)
    assert levels and all(leak for _kind, leak in levels), levels


@pytest.mark.parametrize("html", [
    _W % ("ORA-00942: table or view does not exist", "<h1>ORA-00942: table or view does not exist</h1><p>Il manque un "
          "droit.</p>"),
    _W % ("x", "<p>Le code SQLSTATE[42S02] signifie que la table n'existe pas.</p>"),
    _W % ("x", "<p>find raises ActiveRecord::RecordNotFound when nothing matches.</p>"),
    '<html><head><meta name="description" content="SQLSTATE[HY000] [2002] Connection refused : que faire ?"></head>'
    "<body></body></html>",
    '<html><head><script type="application/ld+json">{"@type":"Article","headline":"SQLSTATE[HY000] [2002] Connection '
    'refused"}</script></head><body></body></html>',
    _W % ("x", "<span class=\"postbody\">Bonjour :<br />Warning: mysql_connect(): Access denied for user 'd'@'h' "
          "(using password: YES) in /home/kevin/www/config.php on line 8<br /></span>"),
    _W % ("x", "<h2>Codes</h2><ul><li>Le code ORA-00942: table or view does not exist</li></ul>"),
    _W % ("x", "<p>Tapez <samp>ORA-01017: invalid username/password; logon denied</samp> dans le moteur.</p>"),
    # a session of a terminal: a <kbd> or a <samp> in the <pre>, a <q> in the quotation
    "<pre><kbd>mysql -u root -p</kbd>\nERROR 1045 (28000): Access denied for user 'root'@'localhost' "
    "(using password: YES)</pre>",
    "<pre><samp>$ php index.php</samp>\nPHP Warning: include(config.php): failed to open stream in "
    "/var/www/html/index.php on line 3</pre>",
    "<blockquote><q>Le serveur</q> a répondu ORA-12541: TNS:no listener</blockquote>",
    # a page of Sphinx
    _W % ("x", '<div class="highlight-text notranslate"><div class="highlight"><pre>$ sqlplus</pre></div></div>'
          "<div>ORA-12541: TNS:no listener</div>"),
])
def test_an_error_a_page_speaks_of_is_quoted(html):
    assert not any(leak for _kind, leak in _levels(html)), _levels(html)


def test_the_text_of_an_oracle_or_sqlstate_message_is_kept_not_the_title_after_it():
    page = _W % ("ORA-12541: TNS:no listener | Carnet DBA",
                 "<div>ORA-12541: TNS:no listener</div><div>SQLSTATE[42S02]: Base table or view not found: 1146 Table "
                 "'shop.orders' doesn't exist</div>")
    messages = sorted(i["message"] for i in found("error_messages", page) if i["kind"] in ("oracle", "sqlstate"))
    assert messages == ["ORA-12541: TNS:no listener",
                        "SQLSTATE[42S02]: Base table or view not found: 1146 Table 'shop.orders' doesn't exist"]


def test_the_level_does_not_depend_on_the_order_of_the_captures():
    from services.extractor import extract_all
    quoted = "<html><body><pre>ORA-00942: table or view does not exist</pre></body></html>"
    shown = "<html><body><div>ORA-00942: table or view does not exist</div></body></html>"
    for first, second in ((quoted, shown), (shown, quoted)):
        pages = [{"html": h, "url": "https://www.acme-shop.example/", "timestamp": ts, "response_headers": None}
                 for h, ts in ((first, "20160101000000"), (second, "20170101000000"))]
        item, = extract_all(pages, "acme-shop.example")["error_messages"]
        assert item["leak"] is True and item["rendering"] == "rendered"

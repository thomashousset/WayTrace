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

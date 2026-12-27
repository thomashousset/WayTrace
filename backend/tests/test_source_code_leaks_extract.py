"""source_code_leaks: server code served as text, and code shown on purpose."""
from __future__ import annotations

import pytest

from tests.category_cases import found


@pytest.mark.parametrize("html,language", [
    ("<html><body><?php $db_pass = 'Tr0ub4dor'; mysql_connect('sql','root',$db_pass); ?></body>", "php"),
    ("<? include('inc/config.php'); echo $title ?>", "php"),
    ("<?= $_GET['page'] ?>", "php"),
    ('<%@ Language=VBScript %><% Response.Write("x") %>', "asp"),
    ('<%@ Page Language="C#" AutoEventWireup="true" CodeBehind="Default.aspx.cs" %>', "asp"),
    ('<%@ page contentType="text/html;charset=UTF-8" import="java.util.*" %>', "jsp"),
    ('<jsp:include page="/WEB-INF/header.jsp" />', "jsp"),
    ('<cfquery name="q" datasource="prod_dsn">SELECT * FROM users</cfquery>', "cfml"),
    ('<!--#include virtual="/includes/header.shtml" -->', "ssi"),
])
def test_unprocessed_code_is_found(html, language):
    items = found("source_code_leaks", html)
    assert items and {i["language"] for i in items} == {language}


def test_a_password_in_the_code_is_masked_and_flagged():
    item, = found("source_code_leaks", "<?php $db_pass = 'Tr0ub4dor'; define('DB_PASSWORD', 'S3cretFAKE'); "
                                        "mysql_connect('sql', 'root', 'Hunter2FAKE'); ?>")
    assert item["has_credentials"] is True
    assert "Tr0ub4dor" not in str(item) and "S3cretFAKE" not in str(item) and "Hunter2FAKE" not in str(item)
    assert "$db_pass = '****'" in item["snippet"]


def test_what_a_php_block_includes_and_a_cf_data_source_are_kept():
    php, = found("source_code_leaks", "<?php require_once('/home/acme/lib/db.inc.php'); $x = 1; ?>")
    assert php["included_files"] == ["/home/acme/lib/db.inc.php"]
    cf, = found("source_code_leaks", '<cfquery datasource="prod_dsn">SELECT 1</cfquery>')
    assert cf["datasource"] == "prod_dsn"


def test_one_code_block_repeated_is_one_finding():
    page = "".join("<p>x</p><? include('inc/header.php'); echo $title ?>" for _ in range(5))
    item, = found("source_code_leaks", page)
    assert item["occurrences"] == 1          # captures, not blocks


@pytest.mark.parametrize("html", [
    '<?xml version="1.0" encoding="UTF-8"?><html><body>x</body></html>',
    "<pre>&lt;?php echo $x; ?&gt;</pre>",
    "<textarea><?php $a = 1; ?></textarea>",
    "<script>var tpl = '<?php echo $x ?>';</script>",
    "<p>50 <% off today %></p>",
    "<?mso-application progid=\"Word.Document\"?>",
    "<p>Write <code>&lt;% Response.Write %&gt;</code> to print</p>",
    "<? this is not code, just a question mark ?>",
    # code a tutorial shows unescaped: a browser prints "<%" as it is
    '<p>Write <code><% Response.Write("a") %></code> then</p>',
    "<pre><?php echo $x; ?></pre>",
    '<pre><%@ page contentType="text/html" import="java.util.*" %></pre>',
    '<pre><cfquery datasource="mydsn">select 1</cfquery></pre>',
    '<blockquote><!--#exec cmd="ls" --></blockquote>',
    # after a <code> of its own, closed first
    '<blockquote>Utilisez <code>Response.Write</code> ainsi : <% Response.Write("a") %></blockquote>',
    '<pre><code>$ cat index.asp</code>\n<% Response.Write("a") %></pre>',
])
def test_code_shown_on_purpose_or_no_code_at_all_is_not_found(html):
    assert found("source_code_leaks", html) == []


def test_a_plain_include_is_a_lead_and_an_exec_a_leak():
    from services.extractor import compute_highlights
    from tests.category_cases import scan
    results = scan('<!--#include virtual="/inc/menu.shtml" --><!--#exec cmd="ls -la" -->')
    levels = {(h["key"], h["severity"]) for h in compute_highlights(results, "example.fr")}
    assert ("leak.source_code_leaks", "LEAK") in levels and ("pivot.source_code_leaks.includes", "PIVOT") in levels

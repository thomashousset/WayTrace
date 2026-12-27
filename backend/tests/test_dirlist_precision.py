"""A directory listing ranks as a leak, so it must be one.

One signal used to decide: a blog post titled "Index of /my-favorite-movies",
an article with a "Parent Directory" link, a table with a "Last modified"
column. Each was reported as "directory listing exposed". A listing now
takes two concordant signs, and the file names it shows are kept.
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services.extractor import compute_highlights, extract_all  # noqa: E402
from services.extractor.dirlist_extract import detect_directory_listing  # noqa: E402

TS = "20200101120000"

APACHE = """<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 3.2 Final//EN">
<html><head><title>Index of /backup</title></head><body>
<h1>Index of /backup</h1>
<table><tr><th valign="top"><img src="/icons/blank.gif" alt="[ICO]"></th><th><a href="?C=N;O=D">Name</a></th>
<th><a href="?C=M;O=A">Last modified</a></th><th><a href="?C=S;O=A">Size</a></th></tr>
<tr><td valign="top"><img src="/icons/back.gif" alt="[PARENTDIR]"></td><td><a href="/">Parent Directory</a></td></tr>
<tr><td><a href="db-2019.sql.gz">db-2019.sql.gz</a></td><td>2019-05-02 10:11</td><td>12M</td></tr>
<tr><td><a href="site.zip">site.zip</a></td><td>2019-05-02 10:12</td><td>80M</td></tr>
<tr><td><a href="logo.png">logo.png</a></td><td>2019-05-02 10:12</td><td>8K</td></tr>
</table><address>Apache/2.4.29 (Ubuntu) Server at www.example.fr Port 80</address></body></html>"""

NGINX = """<html><head><title>Index of /files/</title></head><body><h1>Index of /files/</h1><hr><pre>
<a href="../">../</a>
<a href="report.pdf">report.pdf</a>                                         02-May-2019 10:11    1M
</pre><hr></body></html>"""

# IIS writes the whole path of each entry, and nothing above the root.
IIS = """<html><head><title>www.example.fr - /uploads/</title></head><body><H1>www.example.fr - /uploads/</H1><hr>
<pre><A HREF="/">[To Parent Directory]</A><br><br> 5/2/2019 10:11 AM  12345 <A HREF="/uploads/clients.xlsx">clients.xlsx</A><br>
 5/2/2019 10:12 AM  678 <A HREF="/uploads/notes.txt">notes.txt</A><br>
 5/2/2019 10:13 AM  &lt;dir&gt; <A HREF="/uploads/Mes%20Factures/">Mes Factures</A><br></pre><hr></body></html>"""
IIS_ROOT = """<html><head><title>www.example.fr - /</title></head><body><H1>www.example.fr - /</H1><hr>
<pre> 5/2/2019 10:11 AM  &lt;dir&gt; <A HREF="/docs/">docs</A><br>
 5/2/2019 10:12 AM  21345 <A HREF="/sauvegarde.zip">sauvegarde.zip</A><br></pre><hr></body></html>"""

LIGHTTPD = """<html><head><title>Index of /pub/</title></head><body><h2>Index of /pub/</h2>
<div class="list"><table summary="Directory Listing" cellpadding="0" cellspacing="0">
<thead><tr><th class="n">Name</th><th class="m">Last Modified</th></tr></thead>
<tbody><tr class="d"><td class="n"><a href="../">Parent Directory</a>/</td></tr>
<tr><td class="n"><a href="a.tar.gz">a.tar.gz</a></td></tr></tbody></table></div></body></html>"""

PYTHON = """<html><head><title>Directory listing for /</title></head><body><h1>Directory listing for /</h1><hr><ul>
<li><a href=".env">.env</a></li><li><a href="app.py">app.py</a></li></ul><hr></body></html>"""


@pytest.mark.parametrize("html,url,server", [
    (APACHE, "http://www.example.fr/backup/", "apache"),
    (NGINX, "http://www.example.fr/files/", "apache"),
    (IIS, "http://www.example.fr/uploads/", "iis"),
    (IIS, "http://www.example.fr/Uploads/", "iis"),
    (IIS_ROOT, "http://www.example.fr/", "iis"),
    (LIGHTTPD, "http://www.example.fr/pub/", "lighttpd"),
    (PYTHON, "http://www.example.fr/", "python"),
    # The h1 with attributes, as some themes write it, naming the page's path.
    ('<html><body><h1 class="x">Index of /private</h1></body></html>', "http://www.example.fr/private/", "apache"),
    # The page's own path, encoded in the URL.
    ("<title>Index of /mes documents</title>", "http://www.example.fr/mes%20documents/", "apache"),
])
def test_real_listings_are_found(html, url, server):
    result = detect_directory_listing(html, url, TS)
    assert result is not None
    assert result["server_type"] == server


def test_the_listed_files_are_kept_and_the_sensitive_ones_named():
    result = detect_directory_listing(APACHE, "http://www.example.fr/backup/", TS)
    assert result["entries"] == ["db-2019.sql.gz", "site.zip", "logo.png"]
    assert result["sensitive_entries"] == ["db-2019.sql.gz", "site.zip"]
    iis = detect_directory_listing(IIS, "http://www.example.fr/uploads/", TS)
    assert iis["entries"] == ["clients.xlsx", "notes.txt", "Mes Factures/"]
    assert iis["sensitive_entries"] == ["clients.xlsx"]
    root = detect_directory_listing(IIS_ROOT, "http://www.example.fr/", TS)
    assert root["entries"] == ["docs/", "sauvegarde.zip"] and root["sensitive_entries"] == ["sauvegarde.zip"]


@pytest.mark.parametrize("html,url", [
    # A blog post whose title starts like a listing.
    ("<html><head><title>Index of /my-favorite-movies - Blog de Jean</title></head>"
     "<body><h1>Mes films</h1><p>Voici ma liste.</p></body></html>", "http://www.example.fr/page"),
    # An article that links "Parent Directory".
    ('<p>Cliquez sur <a href="..">Parent Directory</a> pour revenir.</p>', "http://www.example.fr/aide"),
    # A download table with the same columns as a listing.
    ("<table><tr><th>Name</th><th>Last modified</th><th>Size</th></tr>"
     '<tr><td><a href="/docs/guide.pdf">Guide</a></td></tr></table>', "http://www.example.fr/telechargements"),
    # A tutorial explaining what a listing looks like.
    ("<h2>How to disable directory listing</h2><p>Apache shows a page titled "
     "&quot;Index of /&quot; with a Parent Directory link.</p>", "http://www.example.fr/blog/apache"),
    # IIS text quoted without its link.
    ("<p>IIS shows [To Parent Directory] at the top.</p>", "http://www.example.fr/blog/iis"),
    # An article that shows the header of IIS for another folder, and links its own.
    ("<H1>www.example.fr - /uploads/</H1><hr><pre><A HREF=\"/\">[To Parent Directory]</A> "
     '<A HREF="/blog/a.html">a</A></pre>', "http://www.example.fr/blog/"),
    # The title of an article about listings, over three links of the blog.
    ('<h1>Index of / : comment le désactiver</h1><a href="a.html">a</a><a href="b.html">b</a><a href="c.html">c</a>',
     "http://www.example.fr/blog/"),
    # "Index of /my-favorite-movies" on /blog/, with the blog's own links.
    ('<h1>Index of /my-favorite-movies</h1><a href="/blog/a">a</a><a href="/blog/b">b</a><a href="/blog/c">c</a>',
     "http://www.example.fr/blog/"),
])
def test_what_only_looks_like_a_listing(html, url):
    assert detect_directory_listing(html, url, TS) is None


def test_the_blog_post_raises_no_leak():
    page = {"url": "https://www.example.fr/page", "timestamp": TS, "response_headers": None,
            "html": "<title>Index of /my-favorite-movies - Blog de Jean</title><p>hello</p>"}
    results = extract_all([page], "example.fr")
    assert results["directory_listings"] == []
    assert not [h for h in compute_highlights(results, "example.fr") if h["category"] == "directory_listings"]


def test_a_listing_reaches_the_report_with_its_entries():
    page = {"url": "https://www.example.fr/backup/", "timestamp": TS, "response_headers": None, "html": APACHE}
    results = extract_all([page], "example.fr")
    [listing] = results["directory_listings"]
    assert listing["path"] == "/backup/"
    assert listing["entries"][0] == "db-2019.sql.gz"
    assert [h["severity"] for h in compute_highlights(results, "example.fr")
            if h["category"] == "directory_listings"] == ["LEAK"]

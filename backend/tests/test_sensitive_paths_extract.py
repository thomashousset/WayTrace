"""sensitive_paths: the classification of a path, and only the target's."""
from __future__ import annotations

import pytest

from services.extractor.sensitive_paths_extract import classify
from tests.category_cases import found


@pytest.mark.parametrize("path,expected", [
    ("/.git/config", ("vcs", "LEAK")),
    ("/.env.production", ("env", "LEAK")),
    ("/old/wp-config.php.bak", ("config_backup", "LEAK")),
    ("/backup/site-2019.sql.gz", ("db_dump", "LEAK")),
    ("/dl/backup_full_2020.zip", ("backup_archive", "LEAK")),
    ("/certs/server.key", ("key_material", "LEAK")),
    ("/.ssh/id_rsa", ("env", "LEAK")),
    ("/.DS_Store", ("os_artifacts", "PIVOT")),
    ("/phpinfo.php", ("info_pages", "PIVOT")),
    ("/logs/error_log", ("logs", "PIVOT")),
    ("/phpmyadmin/index.php", ("admin_tools", "PIVOT")),
    ("/composer.json", ("manifests", "CONTEXT")),
    ("/CHANGELOG.txt", ("version_files", "CONTEXT")),
    # the old copy of a page is its source; config.inc and config.yml are read
    ("/index.php.old", ("backup_file", "LEAK")),
    ("/admin/login.aspx.orig", ("backup_file", "LEAK")),
    ("/app/config.yml", ("config_file", "LEAK")),
    ("/include/config.inc", ("config_file", "LEAK")),
    # a template, a certificate, a public key: published on purpose
    ("/.env.example", ("env", "PIVOT")),
    ("/.env.dist", ("env", "PIVOT")),
    ("/.env.example.bak", ("env", "LEAK")),
    ("/public-key.pem", ("key_material", "PIVOT")),
    ("/ssl/fullchain.pem", ("key_material", "PIVOT")),
    ("/isrgrootx1.pem", ("key_material", "PIVOT")),
    ("/ca.pem", ("key_material", "PIVOT")),
    ("/dkim-public.pem", ("key_material", "PIVOT")),
    ("/ca-key.pem", ("key_material", "LEAK")),
    ("/root-key.pem", ("key_material", "LEAK")),
    ("/ssl/privkey.pem", ("key_material", "LEAK")),
    ("/cert/server.pem", ("key_material", "LEAK")),
])
def test_a_sensitive_path_is_classified(path, expected):
    assert classify(path) == expected


@pytest.mark.parametrize("path", [
    "/slides/keynote-2019.key", "/blog/how-to-backup-your-site/", "/assets/app.js", "/wp-config.php", "/catalog.pdf",
    "/environment/", "/sitemap.xml",
])
def test_an_ordinary_path_is_not(path):
    assert classify(path) is None


def test_links_of_the_target_are_found_with_their_source_and_tier():
    items = {i["value"]: i for i in found("sensitive_paths",
             '<a href="/backup/db.sql.gz">dump</a><a href="https://files.example.fr/.env">e</a>'
             '<script>fetch("/.git/config")</script><form action="/phpinfo.php"></form>')}
    assert items["/backup/db.sql.gz"]["kind"] == "db_dump" and items["/backup/db.sql.gz"]["source"] == "link"
    assert items["files.example.fr/.env"]["tier"] == "LEAK"
    assert items["/.git/config"]["source"] == "script"
    assert items["/phpinfo.php"]["source"] == "form" and items["/phpinfo.php"]["tier"] == "PIVOT"


def test_a_script_that_names_a_whole_url_of_the_target():
    items = {i["value"]: i for i in found("sensitive_paths",
             '<script>var dump="https://www.example.fr/backup/site-2019.sql.gz";'
             'fetch("https://api.example.fr/.env");var o="https://other.example/backup.sql"</script>')}
    assert set(items) == {"/backup/site-2019.sql.gz", "api.example.fr/.env"}
    assert {i["source"] for i in items.values()} == {"script"}
    assert {i["tier"] for i in items.values()} == {"LEAK"}


def test_the_files_a_page_of_frames_shows():
    """A page of frames is read as its <noframes>; its frames are still links of the page."""
    items = {i["value"]: i for i in found("sensitive_paths",
             '<html><head><title>x</title></head><frameset cols="200,*"><frame src="/phpmyadmin/index.php">'
             '<frame src="/backup/site-2003.sql.gz"><noframes><body><p>Bienvenue</p></body></noframes>'
             '</frameset></html>')}
    assert {v: (i["tier"], i["source"]) for v, i in items.items()} == {
        "/phpmyadmin/index.php": ("PIVOT", "resource"), "/backup/site-2003.sql.gz": ("LEAK", "resource")}


@pytest.mark.parametrize("html", [
    '<a href="https://other.org/backup.sql">a dump on another site</a>',
    '<a href="/wp-config.php">x</a><a href="/slides/keynote-2019.key">k</a>',
    '<a href="mailto:backup.sql@example.fr">m</a>',
    '<a href="/blog/how-to-backup-your-site/">blog</a>',
    '<script>var path = "/assets/app.js";</script>',
])
def test_nothing_of_another_site_nor_ordinary_files(html):
    assert found("sensitive_paths", html) == []

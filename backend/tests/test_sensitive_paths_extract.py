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


@pytest.mark.parametrize("html", [
    '<a href="https://other.org/backup.sql">a dump on another site</a>',
    '<a href="/wp-config.php">x</a><a href="/slides/keynote-2019.key">k</a>',
    '<a href="mailto:backup.sql@example.fr">m</a>',
    '<a href="/blog/how-to-backup-your-site/">blog</a>',
    '<script>var path = "/assets/app.js";</script>',
])
def test_nothing_of_another_site_nor_ordinary_files(html):
    assert found("sensitive_paths", html) == []

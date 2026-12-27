# backend/tests/test_connstring_extract.py
"""Tests for connection string extraction."""
from __future__ import annotations

import pytest

from services.extractor.connstring_extract import extract_connection_strings


# ---------------------------------------------------------------------------
# Positive tests (9)
# ---------------------------------------------------------------------------

def test_mysql_with_credentials_masked():
    html = 'DB_URL=mysql://admin:s3cr3t@db.example.com:3306/mydb'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "mysql"
    assert r["has_credentials"] is True
    assert "s3cr3t" not in r["value"]
    assert "****" in r["value"]


def test_postgresql_with_credentials():
    html = 'postgresql://user:pass123@pg.example.com:5432/production'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "postgresql"
    assert r["has_credentials"] is True
    assert "pass123" not in r["value"]
    assert "****" in r["value"]


def test_mongodb_srv_with_credentials():
    html = 'mongodb+srv://alice:hunter2@cluster0.mongodb.net/mydb?retryWrites=true'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "mongodb+srv"
    assert r["has_credentials"] is True
    assert "hunter2" not in r["value"]


def test_redis_password_only_format():
    html = 'REDIS_URL=redis://:mypassword@redis.example.com:6379/0'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "redis"
    assert r["has_credentials"] is True
    assert "mypassword" not in r["value"]
    assert "****" in r["value"]


def test_smtp_connection():
    html = 'SMTP=smtp://mailuser:mailpass@smtp.example.com:587'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "smtp"
    assert r["has_credentials"] is True


def test_ldap_connection():
    html = 'LDAP=ldap://cn=admin,dc=example,dc=com:secret@ldap.example.com/dc=org'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "ldap"


def test_no_credentials_has_credentials_false():
    html = 'cache: redis://redis.example.com:6379'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "redis"
    assert r["has_credentials"] is False


def test_multiple_connection_strings():
    html = (
        'DB=mysql://user:pass@db.host/mydb '
        'CACHE=redis://cache.host:6379'
    )
    results = extract_connection_strings(html)
    assert len(results) == 2
    types = {r["type"] for r in results}
    assert "mysql" in types
    assert "redis" in types


def test_dedup_same_url():
    url = 'postgres://user:secret@db.host:5432/db'
    html = f'{url} and again {url}'
    results = extract_connection_strings(html)
    assert len(results) == 1


# ---------------------------------------------------------------------------
# False positive tests (4)
# ---------------------------------------------------------------------------

def test_skip_localhost_no_credentials():
    html = 'mysql://localhost:3306/testdb'
    results = extract_connection_strings(html)
    assert results == []


def test_skip_127_0_0_1_no_credentials():
    html = 'redis://127.0.0.1:6379'
    results = extract_connection_strings(html)
    assert results == []


def test_keep_localhost_with_credentials():
    html = 'mysql://root:password@localhost/proddb'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == "mysql"
    assert r["has_credentials"] is True
    assert "password" not in r["value"]


def test_no_match_plain_text():
    html = 'We use MySQL and Redis for our infrastructure.'
    results = extract_connection_strings(html)
    assert results == []


# ---------------------------------------------------------------------------
# Additional drivers (added 2026-05): oracle, cassandra, neo4j, clickhouse,
# mariadb, cockroachdb, rediss (TLS).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scheme", [
    "oracle", "cassandra", "neo4j", "neo4j+s", "clickhouse",
    "mariadb", "cockroachdb", "rediss",
])
def test_additional_drivers_detected_and_masked(scheme):
    html = f'CONN={scheme}://svc:topsecret@host.example.com:1234/db'
    results = extract_connection_strings(html)
    assert len(results) == 1
    r = results[0]
    assert r["type"] == scheme
    assert r["has_credentials"] is True
    assert "topsecret" not in r["value"]
    assert "****" in r["value"]


@pytest.mark.parametrize("scheme", ["mysql+pymysql", "postgresql+psycopg2", "mysql2", "mssql+pyodbc"])
def test_a_driver_named_after_the_database_is_detected_and_masked(scheme):
    results = extract_connection_strings(f"<pre>{scheme}://app:Tilleul2019x@db.acme-shop.example/prod</pre>")
    assert [r["type"] for r in results] == [scheme]
    assert results[0]["value"] == f"{scheme}://app:****@db.acme-shop.example/prod"


def test_an_oracle_thin_login_is_detected_and_masked():
    from tests.category_cases import scan
    html = "<pre>url=jdbc:oracle:thin:crm/Tilleul2019x@db.acme-shop.example:1521:ORCL</pre>"
    r, = extract_connection_strings(html)
    assert r["type"] == "oracle" and r["has_credentials"] is True
    assert r["value"] == "jdbc:oracle:thin:crm/****@db.acme-shop.example:1521:ORCL"
    results = scan(html + "<!-- jdbc:oracle:thin:crm/Tilleul2019x@//db.acme-shop.example:1521/crm -->"
                   '<form><input type="hidden" name="dsn" value="jdbc:oracle:thin:crm/Tilleul2019x@db.acme-shop.example'
                   ':1521:ORCL"></form>')
    assert [f["value"] for f in results["hidden_fields"]] == ["jdbc:oracle:thin:crm/****@db.acme-shop.example:1521:ORCL"]
    assert results["emails"] == []
    assert "illeul2019x" not in str(results)


@pytest.mark.parametrize("password", ["Pa$$w0rd2019", "Tilleul#2019", "Til~leul2019", "Til=leul2019", "Tr0ub4dor&3x",
                                      "S3c!ret#9x", "Kx(9)pq7", "Zq9+Wm2=k"])
@pytest.mark.parametrize("page", ["<pre>url=%s</pre>", "<script>var u='%s';</script>"])
def test_the_end_of_an_oracle_password_is_no_address(password, page):
    """A character an address does not have, and the end of the password read as a mailbox."""
    from tests.category_cases import scan
    results = scan(page % f"jdbc:oracle:thin:crm/{password}@db.acme-shop.example:1521:ORCL", domain="acme-shop.example")
    assert results["emails"] == []
    assert [r["value"] for r in results["connection_strings"]] == ["jdbc:oracle:thin:crm/****@db.acme-shop.example:1521:ORCL"]


def test_unknown_scheme_not_detected():
    # A scheme we don't track must not be picked up as a connection string.
    html = 'see https://example.com/redis://not-a-real-conn'
    results = extract_connection_strings(html)
    assert all(r["type"] not in ("https",) for r in results)


# ---------------------------------------------------------------------------
# "key=value;" strings: ADO.NET, OLE DB, ODBC
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("html,kind,value", [
    ('string cs = "Data Source=SQL01;Initial Catalog=crm;User ID=sa;Password=Orme!2012";', "ado.net",
     "Data Source=SQL01;Initial Catalog=crm;User ID=sa;Password=****"),
    # The login written before the server.
    ('cnx = "User ID=sa;Password=Orme!2012;Data Source=SQL01"', "ado.net", "User ID=sa;Password=****;Data Source=SQL01"),
    ('<!-- "Provider=SQLOLEDB;Data Source=SQL01;User Id=web;Pwd=Orme!2012;" -->', "oledb",
     "Provider=SQLOLEDB;Data Source=SQL01;User Id=web;Pwd=****"),
    ("DRIVER={SQL Server};SERVER=sql.acme-corp.fr;UID=web;PWD=Orme!2012;DATABASE=crm", "odbc",
     "DRIVER={SQL Server};SERVER=sql.acme-corp.fr;UID=web;PWD=****;DATABASE=crm"),
])
def test_a_keyed_connection_string_is_found_and_masked(html, kind, value):
    [found] = extract_connection_strings(html)
    assert found == {"type": kind, "value": value, "has_credentials": True}


def test_a_keyed_string_without_a_password_has_no_credentials():
    [found] = extract_connection_strings("Data Source=SQL01;Initial Catalog=crm;Integrated Security=True")
    assert found["has_credentials"] is False


@pytest.mark.parametrize("html", [
    "the server=1; and the driver = 2", '<a href="?server=a&amp;database=b&amp;password=c1d2e3f4">x</a>',
    "server=web1;path=/;expires=never", 'var server="sql1";',
])
def test_what_only_has_the_keys_is_nothing(html):
    assert extract_connection_strings(html) == []


# ---------------------------------------------------------------------------
# The strings of a documentation
# ---------------------------------------------------------------------------

def _levels(html: str) -> dict[str, list]:
    from services.extractor import compute_highlights, extract_all
    results = extract_all([{"url": "https://www.acme-corp.fr/", "timestamp": "20200115000000", "html": html,
                            "response_headers": None}], "acme-corp.fr")
    return {h["severity"]: h["key"] for h in compute_highlights(results, "acme-corp.fr")
            if h["category"] == "connection_strings"}


@pytest.mark.parametrize("url", [
    "postgres://user:password@localhost:5432/mydb", "mysql://root:root@127.0.0.1/app",
    "mongodb://myDBReader:D1fficultP%40ssw0rd@mongodb0.example.com:27017/?authSource=admin",
    "redis://:p4ssw0rd@redis.example.com:6379/0", "postgresql://postgres:postgres@db:5432/app",
    "amqp://guest:guest@rabbitmq:5672", "mysql://user:password@db.acme-corp.fr/prod", "ftp://anonymous@ftp.acme-corp.fr/pub",
    "Server=myServerAddress;Database=myDataBase;User Id=myUsername;Password=myPassword;",
])
def test_an_example_of_a_documentation_is_context(url):
    assert _levels(f"<pre>{url}</pre>") == {"CONTEXT": "context.connection_strings.examples"}


@pytest.mark.parametrize("url", [
    "mysql://acme:Vr9tQm27xL@localhost/prod", r"User ID=crm;Password=Orme!2012;Data Source=.\\SQLEXPRESS",
    "jdbc:postgresql://localhost:5432/prod?user=app&password=Vr9tQm27xL",
])
def test_a_real_login_on_localhost_is_a_lead(url):
    assert _levels(f"<pre>{url}</pre>") == {"PIVOT": "pivot.connection_strings.local"}


@pytest.mark.parametrize("url", [
    "postgres://acme_app:Vr9tQm27xL@db.acme-corp.fr:5432/prod", "ftp://acme:Sapin2018@ftp.acme-corp.fr/exports/",
    # A weak password on a real host is a leak all the same.
    "mysql://admin:s3cret@db.prod.internal:3306/myapp", "mysql://admin:admin@sql.acme-corp.fr/crm",
])
def test_a_login_to_a_real_host_is_a_leak(url):
    assert _levels(f"<pre>{url}</pre>") == {"LEAK": "leak.connection_strings.credentials"}


def test_a_template_literal_ends_the_connection_string():
    from tests.category_cases import scan
    html = ("<script>const c={cache:`redis://cache01.acme-shop.example:6379/0`,dbPassword:`Zk8!vQ2pLr7xW`,"
            "ldap:`ldap://ldap.acme-shop.example/dc=acme`,db:`postgres://app:Zk8vQ2pLr7@db1.acme-shop.example/prod`}"
            "</script>")
    results = scan(html)
    assert sorted(r["value"] for r in results["connection_strings"]) == [
        "ldap://ldap.acme-shop.example/dc=acme", "postgres://app:****@db1.acme-shop.example/prod",
        "redis://cache01.acme-shop.example:6379/0"]
    assert "Zk8!vQ2pLr7xW" not in str(results) and "Zk8vQ2pLr7" not in str(results)

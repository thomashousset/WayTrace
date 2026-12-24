"""internal_hosts: names of machines, told from properties and mistyped links."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


@pytest.mark.parametrize("html,expected", [
    ("Can't connect to MySQL server on 'sql3.priv.hebergis.lan' (110)", {"sql3.priv.hebergis.lan"}),
    ("<p>Cannot open database on GMSQL01.corp.gavelmoor.local (10.40.7.18)</p>", {"GMSQL01.corp.gavelmoor.local"}),
    ('<script>var c={cache:"redis://redis-master.prod.svc.cluster.local:6379/0"}</script>', {"redis-master.prod.svc.cluster.local"}),
    ('<a href="HTTP://print02:631/">p</a> <a href="http://intranet/">i</a>', {"print02", "intranet"}),
    ('<script>u="https:\\/\\/x";v="http://build-agent-3:8080/job"</script>', {"build-agent-3"}),
    (r"copied from \\GMFILE02\deploy$ and file://srv-docs/a.doc", {"GMFILE02", "srv-docs"}),
])
def test_a_machine_is_named(html, expected):
    assert set(values("internal_hosts", html)) == expected


def test_the_kind_says_where_the_name_comes_from():
    items = found("internal_hosts", r'<a href="http://srv-glpi/">a</a> \\SRV-FILES\compta and //nas.acme.lan/x')
    assert {(i["value"], i["kind"]) for i in items} == {
        ("srv-glpi", "url"), ("SRV-FILES", "share"), ("nas.acme.lan", "suffix")}


@pytest.mark.parametrize("html", [
    '<a href="http://contact/">mistyped</a> <a href="http://localhost:3000/">l</a> <a href="http://your-host/">t</a>',
    "<script>this.options.local=1;e.settings.private;angular.module.internal;x='app.config.local'</script>",
    "<p>printer._ipp._tcp.local, org.freedesktop.DBus.Local, .env.local, docker-compose.local</p>",
    '<a href="https://shop.example.fr/">s</a> <a href="http://10.0.0.5/">i</a>',
    "<p>www.acme.local.example.com sales@acme.localhost</p>",
])
def test_what_is_not_a_machine(html):
    assert values("internal_hosts", html) == []

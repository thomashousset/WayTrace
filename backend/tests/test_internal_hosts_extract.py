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
    # what a manual or a tutorial writes where the name goes
    r"<p>\\serveur\partage, \\monserveur\dossier, \\NomDuServeur\partage</p>",
    '<p>DC01.contoso.local et <a href="https://sp01.contoso.local/">s</a> fs1.fabrikam.lan</p>',
    '<a href="https://kubernetes.default.svc.cluster.local/">k</a>',
    '<p>ssh pi@raspberrypi.local, <a href="http://homeassistant.local:8123/">h</a> http://octopi.local/</p>',
    "<p>Microsoft.EntityFrameworkCore.Query.Internal, io.netty.util.internal, kotlin.reflect.jvm.internal</p>",
    '<p id="opt-networking.sits._name_.local">x</p>',
])
def test_what_is_not_a_machine(html):
    assert values("internal_hosts", html) == []


XITI_2008 = ('<script type="text/javascript">\n<!--\nxtnv = document;\nxtsd = "http://logc5";\nxtsite = "123456";\n'
             'xtn2 = "";\n//-->\n</script><script type="text/javascript" src="/xtcore.js"></script>')


def test_the_collector_of_a_xiti_tag_is_no_machine_and_the_rest_still_is():
    assert values("internal_hosts", XITI_2008) == []
    page = XITI_2008 + '<script>var share = "http://srv-files01/compta/";</script>'
    assert values("internal_hosts", page) == ["srv-files01"]
    # In the tag itself, a name that is not the collector.
    tag = '<script>xtsd = "https://logs1279"; xtsite = "512345"; var nas = "http://srv-files01/";</script>'
    assert values("internal_hosts", tag) == ["srv-files01"]


@pytest.mark.parametrize("html", [
    '<script>var log = "http://logc5";</script>',               # no Xiti tag around it
    '<script>xtsite = "123456";</script><script>var h = "http://logc5";</script>',
    '<script>xtsite = "123456"; var h = "http://logc5:8080/";</script>',    # a port: a machine
])
def test_a_log_server_outside_a_xiti_tag_is_still_named(html):
    assert values("internal_hosts", html) == ["logc5"]


def test_a_namespace_word_is_a_machine_when_written_as_a_host():
    page = ('<a href="http://system.acme.lan/">a</a> <a href="http://windows.acme.local/">b</a> '
            '<a href="http://sun.acme.intra/">c</a> admin@io.acme.lan')
    assert set(values("internal_hosts", page)) == {"system.acme.lan", "windows.acme.local", "sun.acme.intra",
                                                   "io.acme.lan"}


def test_a_name_in_a_template_literal_is_one_in_quotes():
    assert values("internal_hosts", "<script>const db=`sql01.corp.acme.local`,k=`app.settings.local`</script>") == [
        "sql01.corp.acme.local"]

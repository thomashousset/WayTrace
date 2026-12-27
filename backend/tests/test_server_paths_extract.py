"""server_paths: filesystem paths, not URL paths."""
from __future__ import annotations

import pytest

from tests.category_cases import found, values


@pytest.mark.parametrize("html,expected", [
    ("in <b>/home/acmeweb/public_html/inc/db.php</b> on line", "/home/acmeweb/public_html/inc/db.php"),
    ("include('/var/www/vhosts/example.com/httpdocs/lib/a.php')", "/var/www/vhosts/example.com/httpdocs/lib/a.php"),
    (r"at C:\inetpub\wwwroot\shop\default.aspx.cs:line 42", r"C:\inetpub\wwwroot\shop\default.aspx.cs"),
    (r'"file":"C:\\Users\\jdupont\\projects\\site\\src\\app.js"', r"C:\\Users\\jdupont\\projects\\site\\src\\app.js"),
    ("sourceRoot: /Users/marie/dev/acme-front/src/index.js", "/Users/marie/dev/acme-front/src/index.js"),
    (r"mapped drive \\fileserver01\partage\Compta", r"\\fileserver01\partage\Compta"),
    ('<link rel=File-List href="file:///C:/Users/pmartin/AppData/Local/Temp/msohtml1/01/clip_filelist.xml">',
     "file:///C:/Users/pmartin/AppData/Local/Temp/msohtml1/01/clip_filelist.xml"),
    ("<!-- deployed from /home/acme/www/site/ -->", "/home/acme/www/site"),
])
def test_a_filesystem_path_is_found(html, expected):
    assert values("server_paths", html) == [expected]


def test_the_account_and_the_panel_are_read_from_the_path():
    cpanel, = found("server_paths", "error in /home/acmeweb/public_html/inc/db.php")
    assert cpanel["os_user"] == "acmeweb" and cpanel["panel"] == "cpanel" and cpanel["os"] == "unix"
    plesk, = found("server_paths", "at /var/www/vhosts/example.com/httpdocs/index.php")
    assert plesk["panel"] == "plesk" and "os_user" not in plesk
    win, = found("server_paths", r"C:\Users\jdupont\Desktop\site\index.html")
    assert win["os_user"] == "jdupont" and win["os"] == "windows"


@pytest.mark.parametrize("html", [
    '<a href="/home/about/team">x</a> <img src="/usr/local/img.png">',
    '<a href="https://example.com/home/user/public_html/x">x</a>',
    "Visit /home or /opt for options; ratio 3/home/2",
    "<p>Copy it to /home/user and run it.</p>",
    '<a href="/var/www/old-page">archive</a>',
    "<p>Use the drive C: and the folder D:\\ for backups.</p>",
    "<p>The path /Users is where macOS keeps homes.</p>",
])
def test_a_url_path_or_prose_is_not_a_server_path(html):
    assert values("server_paths", html) == []


@pytest.mark.parametrize("html,expected", [
    (r"<p>Fatal error: x in C:\xampp\htdocs\shop\index.php on line 12</p>"
     r"<p>Warning: y in C:\xampp\htdocs\shop\index.php on line 44</p>", [r"C:\xampp\htdocs\shop\index.php"]),
    (r"#0 C:\xampp\htdocs\shop\db.php(5): PDO->__construct()", [r"C:\xampp\htdocs\shop\db.php"]),
    (r"in C:\wamp64\www\acme\x.php on line <i>3</i>", [r"C:\wamp64\www\acme\x.php"]),
    (r"<p>Ouvrez C:\Windows\System32\drivers\etc et relancez le service avec les droits administrateur</p>",
     [r"C:\Windows\System32\drivers\etc"]),
    ("<p>Le script est dans /Users/marie/dev/test.py et se lance ainsi</p>", ["/Users/marie/dev/test.py"]),
    # a space is part of a document's name
    (r"<p>C:\Users\pmartin\Documents\Compte rendu de la reunion du 12 mars.doc</p>",
     [r"C:\Users\pmartin\Documents\Compte rendu de la reunion du 12 mars.doc"]),
    (r"<p>C:\Users\pmartin\Bureau\Liste des clients a relancer 2009.xls</p>",
     [r"C:\Users\pmartin\Bureau\Liste des clients a relancer 2009.xls"]),
    ("<p>clone file:///srv/depot/a.git&quot; done</p>", ["file:///srv/depot/a.git"]),
    ("<p>&lt;a href=&#39;file:///C:/Users/pmartin/x.htm&#39;&gt;</p>", ["file:///C:/Users/pmartin/x.htm"]),
])
def test_a_path_ends_with_its_file(html, expected):
    assert values("server_paths", html) == expected


@pytest.mark.parametrize("path", ["/home/pi/scripts/run.py", "/home/ubuntu/app/main.py", "/home/vagrant/www/a.php",
                                  "/home/monsite/public_html/index.php"])
def test_the_account_of_a_machine_image_or_a_tutorial_names_no_one(path):
    item, = found("server_paths", f"<p>in {path} on line 3</p>")
    assert "os_user" not in item


def test_a_plausible_account_still_names_one():
    item, = found("server_paths", "<p>in /home/john/public_html/shop/a.php on line 3</p>")
    assert item["os_user"] == "john"


def test_a_file_uri_stops_at_a_backtick():
    assert values("server_paths", "<script>const f=`file:///srv/depot/a.git`,p={x:`Zk8!vQ2pLr7xW`}</script>") == [
        "file:///srv/depot/a.git"]

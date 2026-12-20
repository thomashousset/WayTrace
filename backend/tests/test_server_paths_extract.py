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

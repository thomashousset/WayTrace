"""assigned_secrets: a secret given next to its name, never shown."""
from __future__ import annotations

import base64
import json

import pytest

from services.extractor import compute_highlights
from services.extractor.assigned_secrets_extract import mask_secrets
from tests.category_cases import DOMAIN, found, scan
from tests.fake_secrets import BASE62, HEX, fake_bytes, token

GENERATED = token(32, BASE62, "assigned")
HEXA = token(64, HEX, "assigned-hex")
WOO = "cs" + "_" + token(40, HEX, "woo")
LARAVEL = "base64:" + base64.b64encode(token(32, BASE62, "laravel").encode()).decode()


def _basic(login: str) -> str:
    return "Basic " + base64.b64encode(login.encode()).decode()


def _values(html: str) -> list[str]:
    return [i["value"] for i in found("assigned_secrets", html)]


@pytest.mark.parametrize("html,value,secret", [
    # Scripts and the state of a page.
    (f'<script>var c={{clientSecret:"{GENERATED}"}}</script>', "clientSecret=****", GENERATED),
    (f'<script type="application/json">{{"JWT_SECRET":"{GENERATED}"}}</script>', "JWT_SECRET=****", GENERATED),
    (f'<script>AWS.config.update({{secretAccessKey:"{GENERATED}"}})</script>', "secretAccessKey=****", GENERATED),
    (f'<script>new Api({{consumerSecret:"{WOO}"}})</script>', "consumerSecret=****", WOO),
    (f'<script>self.__next_f.push([1,"{{\\"authToken\\":\\"{GENERATED}\\"}}"])</script>', "authToken=****", GENERATED),
    ('<script>var ldapPassword = "Winter2012";</script>', "ldapPassword=****", "Winter2012"),
    ("<pre>$db_pass = \"chablis69\";</pre>", "db_pass=****", "chablis69"),
    (f"<script>encryptionKey='{HEXA}'</script>", "encryptionKey=****", HEXA),
    # The environment a debug page prints: Laravel, Symfony, phpinfo(), .env.
    ('<table><tr><td>DB_PASSWORD</td><td>"Hetre#7781"</td></tr></table>', "DB_PASSWORD=****", "Hetre#7781"),
    (f"<table><tr><td>APP_KEY</td><td>{LARAVEL}</td></tr></table>", "APP_KEY=****", LARAVEL),
    (f'<tr><th>APP_SECRET</th><td><pre class=sf-dump>"<span class=sf-dump-str title="64 characters">{HEXA}</span>"'
     "</pre></td></tr>", "APP_SECRET=****", HEXA),
    ('<tr><td class="e">MYSQL_PASSWORD </td><td class="v">Sapin44!rouge </td></tr>', "MYSQL_PASSWORD=****", "Sapin44!rouge"),
    ("<tr><td class=\"e\">$_SERVER['SMTP_PASS']</td><td class=\"v\">Buis_2018x</td></tr>", "SMTP_PASS=****", "Buis_2018x"),
    ("<pre>DB_HOST=sql1\nDB_PASSWORD=Hetre77!z\n</pre>", "DB_PASSWORD=****", "Hetre77!z"),
    ("<pre>define( 'DB_PASSWORD', 'xK9!pQ2z' );</pre>", "DB_PASSWORD=****", "xK9!pQ2z"),
    ('<pre>&lt;add key=</pre><add key="SmtpPassword" value="Viorne88!"/>', "SmtpPassword=****", "Viorne88!"),
    # The arguments of a stack trace.
    ("<br>#0 /srv/www/db.php(14): PDO-&gt;__construct('mysql:host=192....', 'acme', 'Bois!2014')",
     "PDO->__construct(..., 'acme', '****')", "Bois!2014"),
    ("<pre>#1 mysqli_connect('sql1', 'acme', 'T1lleul92')</pre>", "mysqli_connect(..., 'acme', '****')", "T1lleul92"),
    ("<pre>#1 ftp_login(Resource id #3, 'acme', 'Ch4rme!x')</pre>", "ftp_login(..., 'acme', '****')", "Ch4rme!x"),
    # A user and a password in base64.
    (f'<script>h={{Authorization:"{_basic("acme_api:Chene2019!")}"}}</script>',
     "Authorization: Basic acme_api:****", "Chene2019!"),
    ('<script>h["Authorization"]="Basic "+btoa("acme_api:Chene2019!")</script>',
     "Authorization: Basic acme_api:****", "Chene2019!"),
])
def test_a_secret_next_to_its_name_is_found_and_masked(html, value, secret):
    results = scan(html)
    assert [i["value"] for i in results["assigned_secrets"]] == [value]
    assert len(results["assigned_secrets"][0]["secret_sha8"]) == 8
    results["highlights"] = compute_highlights(results, DOMAIN)
    assert ("LEAK", "leak.assigned_secrets") in {(h["severity"], h["key"]) for h in results["highlights"]}
    dumped = json.dumps(results, ensure_ascii=False)
    assert secret not in dumped
    assert base64.b64encode(f"acme_api:{secret}".encode()).decode() not in dumped


@pytest.mark.parametrize("html", [
    # Labels, messages, rules, names of fields and routes.
    '{password:"Password",confirm_password:"Confirm1!x",forgot_password:"Forgot2?",secret:"Question secrète"}',
    '{passwordMinLength:"12345678",passwordPolicy:"Str0ng!x",password_hint:"8chars!x",resetPassword:"R3set!now"}',
    'pwdField="txtPassword1";tokenName="csrfmiddlewaretoken";password="user.password2";pass="#pwd1";pwd="/reset/2"',
    'password:"^(?=.*[A-Z])(?=.*[0-9]).{8,}$";password="{{ form.pwd1 }}";password="${DB_PASS1}";password="[FILTERED]"',
    'secretariat:"02.40.12.34.56";bypass:"v2beta!x1";compass:"n0rth!east2";passage:"Pommeraye44!"',
    # Per-visitor and publishable values.
    f'csrf_secret:"{GENERATED}";form_secret:"{GENERATED}"',
    'client_secret:"pi_3NxabcDEF12_secret_9zZxYw81KkQq"',
    'secret:"2b2ba1b7ae"',                            # a photo of Flickr
    'authToken:"";clientSecret:null;password:void 0',
    # A framework that hides its own.
    '</script><td>SECRET_KEY</td><td>&#39;********************&#39;</td><script>',
    '</script><tr><td>DB_PASSWORD</td><td></td></tr><tr><td>DB_HOST</td><td>srv9-sql.acme.fr</td></tr><script>',
    '</script><td class="e">mysqli.default_pw</td><td class="v"><i>no value</i></td><script>',
    # What a documentation writes.
    '</script><pre>DB_PASSWORD=changeme MYSQL_ROOT_PASSWORD=my-secret-pw POSTGRES_PASSWORD=mysecretpassword</pre><script>',
    "</script><pre>define('DB_PASSWORD', 'votre_mot_de_passe'); DB_PASSWORD: \"S3cur3P@ss\"</pre><script>",
    '</script><pre>mysqli_connect("localhost", "root", "password") new PDO($dsn, $user, $pass)</pre><script>',
    f'</script><pre>{_basic("user:password")} {_basic("Aladdin:open sesame")} {_basic("demo:demo")}</pre><script>',
    'h={Authorization:"Basic "+btoa(user+":"+pass)}; // Basic authentication, Basic information',
    "['login','password','Azerty99!']",
    # The iframe of a WordPress embed.
    '</script><iframe class="wp-embedded-content" data-secret="qVlAe7ajfF" src="x#?secret=qVlAe7ajfF"></iframe><script>',
])
def test_what_only_looks_like_one_is_not(html):
    assert _values(f"<script>{html}</script>") == []


def test_a_key_of_a_known_format_stays_with_api_keys():
    key = "sk" + "_live_" + token(24, BASE62, "stripe-assigned")
    results = scan(f'<script>var stripeSecretKey="{key}"</script>')
    assert results["assigned_secrets"] == [] and len(results["api_keys"]) == 1


def test_unprocessed_php_stays_with_source_code_leaks():
    results = scan("<?php $db_pass = 'Tr0ub4dor'; mysql_connect('sql','root',$db_pass); ?>")
    assert results["assigned_secrets"] == [] and len(results["source_code_leaks"]) == 1


@pytest.mark.parametrize("html", [
    # the class names of a build, under a key named like a secret
    '<script>var s={pass:"Status_pass__9xK2a",pwd:"Form_pwd__3Hq7x",secret:"Card_secret__aB1-z",fail:"Status_fail__k2P9q",'
    'password:"Login_password__x9Kq2"}</script>',
    '<script>var s={pass:"_pass_12d9k_7",pwd:"_pwd_9fk2a_12",secret:"_secret_x81bz_3"}</script>',
    # a ticket or a state, with no user nor server near
    '<script>var t={pass:"bg-green-500",fail:"bg-red-500"};var p={pass:"premium_2023"};var q={pass:"3-day-pass"}</script>',
    '<script>var offre={pass:"Festival2023",prix:89}</script>',
])
def test_a_class_name_or_a_ticket_is_no_password(html):
    assert _values(html) == []


@pytest.mark.parametrize("html,value", [
    ('<script>var c={client_secret:"prod_secret_9f8e7d6c"}</script>', "client_secret=****"),
    ('<script>var c={password:"acme_pass_2019abc"}</script>', "password=****"),
    ('<script>var c={secret:"acme_secret_a1b2c3d4"}</script>', "secret=****"),
    ('<pre>$pass = "Tilleul2019x";</pre>', "pass=****"),
    ('<script>var m={smtp:{pass:"Tilleul2019x"}}</script>', "pass=****"),
])
def test_a_secret_shaped_like_a_name_is_still_one(html, value):
    assert _values(html) == [value]


_ACCOUNT_KEY = base64.b64encode(fake_bytes(64, "azure-storage")).decode()
_ACCESS_KEY = base64.b64encode(fake_bytes(32, "azure-bus")).decode()


@pytest.mark.parametrize("html,value", [
    (f"<pre>DefaultEndpointsProtocol=https;AccountName=acmestorage;AccountKey={_ACCOUNT_KEY};"
     "EndpointSuffix=core.windows.net</pre>", "AccountKey=****"),
    (f'<script>var c="DefaultEndpointsProtocol=https;AccountName=acmestorage;AccountKey={_ACCOUNT_KEY}"</script>',
     "AccountKey=****"),
    (f'<add name="Storage" connectionString="DefaultEndpointsProtocol=https;AccountName=acmestorage;'
     f'AccountKey={_ACCOUNT_KEY};EndpointSuffix=core.windows.net" />', "AccountKey=****"),
    (f'<script>var c={{"accountKey":"{_ACCOUNT_KEY}"}}</script>', "accountKey=****"),
    (f"<pre>Endpoint=sb://acme-shop-example-bus.servicebus.windows.net/;SharedAccessKeyName=RootManageSharedAccessKey;"
     f"SharedAccessKey={_ACCESS_KEY}</pre>", "SharedAccessKey=****"),
])
def test_the_key_of_an_azure_connection_string_is_found_and_masked(html, value):
    results = scan(html + f"<!-- {html} -->")
    assert [i["value"] for i in results["assigned_secrets"]] == [value]
    assert _ACCOUNT_KEY not in json.dumps(results) and _ACCESS_KEY not in json.dumps(results)


def test_the_same_secret_has_the_same_fingerprint():
    a, b = found("assigned_secrets", f'<script>a={{clientSecret:"{GENERATED}"}};b={{appSecret:"{GENERATED}"}}</script>')
    assert a["value"] != b["value"] and a["secret_sha8"] == b["secret_sha8"]


def test_two_secrets_under_one_name_are_two_findings():
    assert _values('<script>a={password:"Hetre#7781"};b={password:"Charme#902"}</script>') == ["password=****"] * 2


@pytest.mark.parametrize("html", [
    "<!-- DB_PASSWORD = 'Hetre#7781' (old server) -->",
    "<b>Fatal error</b>: Uncaught PDOException in PDO->__construct('mysql:host=sql', 'acme', 'Hetre#7781') "
    "thrown in <b>/srv/www/db.php</b> on line <b>14</b>",
    "<!-- cnx: Server=sql1;Database=crm;User ID=sa;Password=Hetre#7781; -->",
    "<script>cam={ip:'192.168.4.22',user:'viewer',pass:'Hetre#7781'}</script>",
])
def test_no_other_category_quotes_the_secret(html):
    results = scan(html)
    results["highlights"] = compute_highlights(results, DOMAIN)
    assert "Hetre#7781" not in json.dumps(results)


def test_mask_secrets_leaves_ordinary_text_alone():
    text = "Password: required. See https://www.example.fr/?q=secret and <b>pass</b> it on."
    assert mask_secrets(text) == text


def test_a_hostile_page_takes_linear_time():
    """Names repeated with nothing after them, and cells that never end."""
    import time
    from services.extractor.assigned_secrets_extract import find_secrets

    def cost(piece: str, n: int) -> float:
        text = piece * n
        best = float("inf")
        for _ in range(3):
            t = time.process_time()
            find_secrets(text)
            best = min(best, time.process_time() - t)
        return best

    for piece in ("password", "secret_", "DB_PASSWORD</td><td>", "DB_PASSWORD='", "PDO->__construct('a',", "Basic AAAA"):
        assert cost(piece, 8000) < 6 * cost(piece, 2000) + 0.05, piece

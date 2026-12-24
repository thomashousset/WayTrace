"""Pages that give a password without quotes around it, and pages that only
speak of one. Written before the rules that tell them apart
(services/extractor/clear_secrets.py) and used to set them.

Each case is (what it is, HTML, the secret). ``GIVEN``: the page gives a
password: it is a finding, and is masked wherever the page is quoted.
``DOUBTFUL``: it may be one, and nothing proves it: masked, not a finding.
``NOT_ONE``: a form, a rule, a documentation, a translation: nothing is found
and the text of the page is kept as it is (the third term is then a piece of
that text). None of these passwords exists.
"""
from __future__ import annotations

from tests.fake_secrets import BASE62, HEX, token

AWS = token(40, BASE62 + "/+", "clear-aws")
HEXA = token(64, HEX, "clear-hexa")
RAND = token(24, BASE62, "clear-random")

GIVEN: list[tuple[str, str, str]] = [
    # --- what print_r, var_dump and the like leave on a page
    ("print_r of $_ENV", "<pre>Array\n(\n    [APP_ENV] => production\n    [DB_PASSWORD] => Hetre#7781\n)\n</pre>", "Hetre#7781"),
    ("print_r, a word in capitals", "<pre>Array\n(\n    [DB_PASSWORD] => Tilleul\n    [DB_HOST] => sql1\n)\n</pre>", "Tilleul"),
    ("print_r without <pre>", "<body>Array ( [db_user] => acme [db_pass] => ch4rme77 [db_name] => crm ) </body>", "ch4rme77"),
    ("print_r, arrow escaped", "<pre>    [smtp_password] =&gt; Bois!2014\n    [smtp_port] =&gt; 587</pre>", "Bois!2014"),
    ("print_r of an object", "<pre>Config Object\n(\n    [password:protected] => Frene-88x!\n    [ttl] => 60\n)</pre>", "Frene-88x!"),
    ("print_r, private with its class", "<pre>    [secret:App\\Mail\\Config:private] => " + RAND + "\n</pre>", RAND),
    ("print_r, a hash", "<pre>[user_login] => paul\n[user_pass] => $P$BdY7kZ0qW9s8uV5tR4e3w2q1a0Z9y8.\n</pre>", "$P$BdY7kZ0qW9s8uV5tR4e3w2q1a0Z9y8"),
    ("var_dump", '<pre>array(2) {\n  ["DB_PASSWORD"]=>\n  string(10) "Hetre#7781"\n  ["DB_HOST"]=>\n  string(4) "sql1"\n}</pre>', "Hetre#7781"),
    ("var_dump escaped", "<pre>  [&quot;ftp_pass&quot;]=&gt;\n  string(9) &quot;Ch4rme!xy&quot;\n</pre>", "Ch4rme!xy"),
    ("var_dump of a private property", '<pre>  ["password":"Db":private]=>\n  string(9) "Ch4rme!xy"\n</pre>', "Ch4rme!xy"),
    ("var_dump on one line", 'object(stdClass)#1 (2) { ["user"]=> string(4) "acme" ["password"]=> string(9) "Ch4rme!xy" }', "Ch4rme!xy"),
    # --- configuration files served as they are, or pasted
    ("YAML", "<pre>database:\n  host: sql1.acme.fr\n  username: acme\n  password: Hetre#7781\n  port: 3306\n</pre>", "Hetre#7781"),
    ("YAML served bare", "production:\n  adapter: mysql2\n  username: crm\n  password: xK9pQ2zW\n  host: 10.1.2.3\n", "xK9pQ2zW"),
    ("YAML in coloured spans", '<pre><span class="na">username</span><span class="p">:</span> <span class="s">acme</span>\n'
     '<span class="na">password</span><span class="p">:</span> <span class="s">Hetre#7781</span>\n</pre>', "Hetre#7781"),
    ("YAML, a compound name", "<pre>mailer_password: Viorne88!\nmailer_host: smtp.acme.fr\n</pre>", "Viorne88!"),
    ("YAML, comment after it", "<pre>  password: Hetre#7781  # changer en mars\n  port: 21\n</pre>", "Hetre#7781"),
    ("Symfony parameters.yml", "<pre>parameters:\n    database_user: acme\n    database_password: s4pinVert\n    secret: " + HEXA + "\n</pre>", "s4pinVert"),
    ("Symfony, its secret", "<pre>parameters:\n    locale: fr\n    secret: " + HEXA + "\n</pre>", HEXA),
    ("AWS credentials file", f"<pre>[default]\naws_access_key_id = AKIA0000\naws_secret_access_key = {AWS}\n</pre>", AWS),
    ("AWS, no spaces", f"<pre>aws_secret_access_key={AWS}</pre>", AWS),
    ("AWS, one line a break", f"region=eu-west-3<br>aws_secret_access_key={AWS}<br>output=json", AWS),
    ("Java properties", "<pre>spring.datasource.username=crm\nspring.datasource.password=Orme2016!\n</pre>", "Orme2016!"),
    ("properties, spaces", "<pre>mail.smtp.password = Orme2016!\nmail.smtp.port = 25</pre>", "Orme2016!"),
    ("ini", "<pre>[ftp]\nhost=ftp.acme.fr\nftp_user=acme\nftp_pass=Bouleau_44z\n</pre>", "Bouleau_44z"),
    ("rclone, rsync", "<pre>client_id = 42\nclient_secret = " + RAND + "\n</pre>", RAND),
    ("my.cnf", "<pre>[client]\nuser=backup\npassword=Ronce!2091\nsocket=/tmp/mysql.sock\n</pre>", "Ronce!2091"),
    ("shell export", "<pre>export db_password=Ronce!2091\nexport db_host=sql1</pre>", "Ronce!2091"),
    ("in a textarea", "<textarea rows=4>user=backup\npassword=Ronce!2091\n</textarea>", "Ronce!2091"),
    # --- sentences and lists of a page
    ("Mot de passe :", "<p>Espace membres. Identifiant : chorale<br>Mot de passe : Quercus75</p>", "Quercus75"),
    ("alone", "<p>Mot de passe : Quercus75</p>", "Quercus75"),
    ("in bold", "<p><strong>Mot de passe :</strong> Quercus75<br>Bonne visite</p>", "Quercus75"),
    ("sign outside the bold", "<li><b>Mot de passe</b> : Quercus75</li>", "Quercus75"),
    ("value in bold", "<p>Mot de passe : <b>Quercus75</b></p><p>À bientôt</p>", "Quercus75"),
    ("non-breaking spaces", "<p>Mot&nbsp;de&nbsp;passe&nbsp;:&nbsp;Quercus75</p>", "Quercus75"),
    ("next cell", "<table><tr><td>Mot de passe :</td><td>Quercus75</td></tr></table>", "Quercus75"),
    ("with what it is for", "<p>Mot de passe du wifi : Ch3neVert</p>", "Ch3neVert"),
    ("mdp", "<p>login : acme / mdp : t1lleul92</p>", "t1lleul92"),
    ("Password:", "<p>Username: press<br>Password: Hawthorn#19</p>", "Hawthorn#19"),
    ("a dash between the two", "<p>Login: press - Password: Hawthorn#19</p>", "Hawthorn#19"),
    ("password then login", "<p>Password: Hawthorn#19, login: press</p>", "Hawthorn#19"),
    ("end of a sentence", "<p>The files are on our FTP. Password: Hawthorn#19. Ask Paul for the rest.</p>", "Hawthorn#19"),
    ("Zoom", "<p>Meeting ID: 812 3456 7890<br>Passcode: 8Gx2Kq</p>", "8Gx2Kq"),
    ("protected document", "<p><a href='/cr.pdf'>Compte rendu</a> (mot de passe : ag2019MJC)</p>", "ag2019MJC"),
    ("definition list", "<dl><dt>User:</dt><dd>partner</dd><dt>Password:</dt><dd>Sorbus-2017x</dd></dl>", "Sorbus-2017x"),
    ("in guillemets", "<p>Mot de passe : « Quercus75 »</p>", "Quercus75"),
    ("Passwort", "<p>Benutzername: gast<br>Passwort: Eiche_2015</p>", "Eiche_2015"),
    ("contraseña", "<p>Usuario: prensa<br>Contraseña: Roble2016</p>", "Roble2016"),
    # --- written after the rules, to judge them
    ("with an equals sign", "<p>Pour accéder à la galerie photo : mot de passe = Mariage2012</p>", "Mariage2012"),
    ("a list with breaks", "<div class=intranet>Accès intranet<br/>Utilisateur : <i>delegue</i><br/>Mot de passe : <i>Cgt69!sud</i></div>", "Cgt69!sud"),
    ("a mail with one's login", "<p>Voici vos identifiants :</p><ul><li>Login : jdupont</li><li>Mot de passe : fR8kz2Pm</li></ul>", "fR8kz2Pm"),
    ("a guest network", "<p>The wifi password is on the board. Network: Guest-Hall, Password: BlueSky#42</p>", "BlueSky#42"),
    ("YAML, pass", "<pre>smtp:\n  host: mail.acme.fr\n  user: noreply\n  pass: G7!kdPz0\n</pre>", "G7!kdPz0"),
    ("ini, pwd", "<pre>[database]\nhost = localhost\nname = shop\nuser = shop\npwd = sh0p!2008\n</pre>", "sh0p!2008"),
    ("print_r, breaks for lines", "<!DOCTYPE html><html><body>[dbpassword] => Tx81-pzQ<br>[dbname] => shop<br></body></html>", "Tx81-pzQ"),
    ("redis", "<pre>redis.password=9fKz72LmQ1\nredis.port=6379</pre>", "9fKz72LmQ1"),
    ("of a meeting", "<p>Mot de passe de la réunion : gR45tz</p>", "gR45tz"),
    ("in a sentence", "<p>Access your files with user <b>client</b> and password: <b>Dossier-2020</b></p>", "Dossier-2020"),
    ("row of a table, in code", "<table><tr><th>Password:</th><td><code>zX81spec!</code></td></tr></table>", "zX81spec!"),
    ("dashes between the items", "<p>FTP : ftp.acme.fr – Login : web – Mdp : 4lpages!</p>", "4lpages!"),
    ("argument of a command", "<pre>$ mysqldump --host=sql1 --db-password=Kr4ken!77 shop > shop.sql</pre>", "Kr4ken!77"),
    ("between brackets", "<p>(login : visiteur, mot de passe : Musee1983)</p>", "Musee1983"),
    ("Kennwort", "<p>Kennwort: Wald#1901</p>", "Wald#1901"),
    ("a semicolon between the two", "<p>login=acme;password=Fj0rd!nord</p>", "Fj0rd!nord"),
]

DOUBTFUL: list[tuple[str, str, str]] = [
    ("a number", "<p>Mot de passe : 482913</p>", "482913"),
    ("a passcode", "<p>Meeting ID: 812 3456 7890 Passcode: 482913</p>", "482913"),
    ("a word, beside a login", "<p>Identifiant : chorale<br>Mot de passe : tilleul</p>", "tilleul"),
    ("a word, beside a login, on one line", "<p>login: press / password: hawthorn</p>", "hawthorn"),
    ("a word in a YAML", "<pre>  host: sql1.acme.fr\n  username: acme\n  password: tilleul\n  port: 3306\n</pre>", "tilleul"),
    ("a word under a name that leaves no doubt", "<pre>db_password: tilleul\n</pre>", "tilleul"),
    ("a word in a print_r", "<pre>    [password] => tilleul\n    [port] => 21\n</pre>", "tilleul"),
    ("a word of an ini", "<pre>[client]\nuser=backup\npassword=hawthorn\n</pre>", "hawthorn"),
    ("said to be an example", "<p>For example: Password: Hawthorn#19</p>", "Hawthorn#19"),
    ("said to be an example, after", "<p>Password: Hawthorn#19 (example)</p>", "Hawthorn#19"),
    ("the one of a demo", "<p>Demo account. User: visitor, password: V1sit0r!x</p>", "V1sit0r!x"),
    ("the one of the factory", "<p>Default login: admin, default password: Rt54#gw9</p>", "Rt54#gw9"),
    ("par défaut", "<p>Mot de passe par défaut : Rt54#gw9</p>", "Rt54#gw9"),
    ("a sentence goes on after it", "<p>Password: Hawthorn#19 will expire on Monday</p>", "Hawthorn#19"),
    ("two words joined", "<p>Mot de passe : Bois&amp;Foret</p>", "Bois&amp;Foret"),
    ("a word in an .env", "<pre>DB_HOST=sql1\nDB_PASSWORD=tilleul\n</pre>", "tilleul"),
    ("a word in the table of a debug page", '<table><tr><td>DB_PASSWORD</td><td>"tilleul"</td></tr></table>', "tilleul"),
    ("a password that is only a sign away from an example, printed", "<b>Notice</b>: <pre>Array ( [host] => localhost [user] => root [pass] => r00t!acme [db] => prod )</pre>", "r00t!acme"),
    ("the sign on the next line", "<p>Mot de passe<br>: Plage2011</p>", "Plage2011"),
    ("capitals and a year", "<p>Mot de passe : MJC2019</p>", "MJC2019"),
]

NOT_ONE: list[tuple[str, str, str]] = [
    # --- forms
    ("login form", '<form><label>Identifiant :</label><input name="log"><label>Mot de passe :</label><input type="password" '
     'name="pwd"><input type="submit" value="Connexion1"> Se souvenir de moi</form>', "Mot de passe"),
    ("login form in a table", '<table><tr><td>Username:</td><td><input name=u></td></tr><tr><td>Password:</td><td><input '
     'type=password name=p class=champ12x></td></tr><tr><td>Login2</td></tr></table>', "Login2"),
    ("old form, attributes without quotes", "<input type=password name=pwd2x size=10 class=c0l12b>Password: <input>", "Password:"),
    ("form without tags left", "<p>Login: Password: Remember me Forgot password?</p>", "Remember me"),
    ("mandatory", "<p>Mot de passe : obligatoire</p>", "obligatoire"),
    ("mandatory, starred", "<p>Password: Required*</p>", "Required*"),
    ("a button", "<p>Mot de passe : <button>Afficher</button></p>", "Afficher"),
    ("a link", '<p>Mot de passe : <a href="/oubli2">Oublié?</a></p>', "Oublié?"),
    ("placeholder", '<input placeholder="Mot de passe : 8caract.min" title="Password: Azerty12x">Bienvenue', "Bienvenue"),
    ("show and hide", "<p>Password: Show|Hide</p>", "Password:"),
    ("masked", "<p>Password: ********</p><p>Password: ••••••••</p><p>Password: xxxxxxx1</p>", "xxxxxxx1"),
    ("empty then a title", "<p>Mot de passe :</p><h2>Actualités 2019</h2>", "Actualités 2019"),
    ("a login beside a form", "<p>Identifiant : votre e-mail<br>Mot de passe : Connexion</p>", "Connexion"),
    # --- rules
    ("a length", "<p>Password: must contain 8 characters</p>", "must contain 8 characters"),
    ("a length, no space", "<p>Password: 8characters minimum, 1 digit</p>", "8characters"),
    ("a range", "<p>Mot de passe : 8-20caractères</p>", "8-20caractères"),
    ("min8", "<p>Password: min.8chars</p>", "min.8chars"),
    ("a set of characters", "<p>Password: a-z,A-Z,0-9</p>", "a-z,A-Z,0-9"),
    ("a rule of Laravel", "<pre>password: required|min:6|confirmed</pre>", "required|min:6|confirmed"),
    ("a policy", "<p>Mot de passe : au moins 12 caractères dont 1 chiffre</p>", "au moins 12"),
    ("strength", "<p>Password strength: Str0ng!x</p>", "Str0ng!x"),
    ("a renewal", "<p>Mot de passe expiré : 90jours/an</p>", "90jours/an"),
    ("a hint", "<p>Password hint: Rover2x!</p>", "Rover2x!"),
    # --- technical prose
    ("an algorithm", "<p>Password: SHA-256 with a salt</p><p>Password: SHA-256</p><p>Mot de passe : AES256</p>", "SHA-256"),
    ("bcrypt", "<li>password: bcrypt12</li><li>password: MD5-hashed</li>", "MD5-hashed"),
    ("a standard", "<p>Password: RFC2617.</p><p>Password: OAuth2.</p><p>Password: CVE-2019-11510</p>", "CVE-2019-11510"),
    ("a product", "<p>Password: Office365 account needed</p><p>Mot de passe : Windows10.</p>", "Office365"),
    ("a type", "<pre>password: string\npassword: String!\npassword: string(60)\npassword: varchar(255)</pre>", "varchar(255)"),
    ("OpenAPI", "<pre>required:\n  - username\n  - password\nproperties:\n  username:\n    type: string\n  password:\n    type: string\n"
     "    minLength: 8\n</pre>", "minLength: 8"),
    ("TypeScript", "<pre>interface Login {\n  username: string;\n  password: string;\n  otp2: number;\n}</pre>", "password: string;"),
    ("Python", "<pre>class Login(BaseModel):\n    username: str\n    password: SecretStr\n    db_password: str = Field(min_length=8)</pre>",
     "password: SecretStr"),
    ("code, a variable", "<pre>form_password = form.password2\ndb_password = cfg.pass1\nsecret_key = os.environ['K1']</pre>", "cfg.pass1"),
    ("code, a call", "<pre>db_password = get_pass2()\nuser_password = input('Password: ')\npassword: hash_pw(raw1)</pre>", "get_pass2()"),
    ("an article", "<p>Mot de passe : comment bien le choisir en 2019 ?</p><h1>Password: the end of an era</h1>", "comment bien le choisir"),
    ("a title", "<title>Password: 10 tips</title><h2>Mots de passe : 5erreurs à éviter</h2>", "5erreurs"),
    ("a date", "<p>Changement de mot de passe : 12/03/2019. Password: 24h/24</p>", "12/03/2019"),
    ("an address", "<p>Password: help@acme.fr</p><p>Mot de passe : www.acme2.fr/oubli</p><p>Password: https://a1.fr/</p>", "help@acme.fr"),
    ("a changelog", "<li>Password: fixed #1234</li><li>password: PR#5512</li>", "fixed #1234"),
    # --- documentation examples
    ("docs, the very word", "<pre>username: user\npassword: password\npassword: changeme\npassword: P@ssw0rd\npassword: secret123</pre>", "P@ssw0rd"),
    ("docs, in French", "<pre>mot de passe : votre_mot_de_passe\npassword: MotDePasse1\ndb_password=votre-mot-de-passe</pre>", "MotDePasse1"),
    ("docs, templates", "<pre>password: ${DB_PASS1}\npassword: {{ db_pass1 }}\npassword: &lt;your-password1&gt;\npassword: $DB_PASS1\n"
     "password: %env(DB_PASS1)%\npassword: ENC(G6N718UuyPE5bHyWKyuLQ)</pre>", "${DB_PASS1}"),
    ("docs of AWS", "<pre>aws_access_key_id = AKIAIOSFODNN7EXAMPLE\naws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY</pre>",
     "bPxRfiCYEXAMPLEKEY"),
    ("docs of AWS, a hole", "<pre>aws_secret_access_key = YOUR_SECRET_KEY1\naws_secret_access_key=xxxxxxxxxxxxxxxxxxxx</pre>", "YOUR_SECRET_KEY1"),
    ("docs of print_r", "<pre>[password] => Array\n[password] => password\n[password] => ********\n[pass] => string\n[password] => </pre>",
     "=> password"),
    ("errors of a form, printed", "<pre>[password] => Le mot de passe est obligatoire\n[password] => required\n[password] => The password2 "
     "field is required.</pre>", "est obligatoire"),
    # --- translations
    ("i18n in a script", "<script>var i={password:'Votre mot de passe',password2:'Confirmez',pwd:'Mot de passe :'}</script>Bienvenue", "Bienvenue"),
    ("i18n in YAML", "<pre>fr:\n  username: Identifiant\n  password: Mot de passe\n  login: Connexion\nde:\n  username: Benutzername\n"
     "  password: Passwort\nes:\n  username: Usuario\n  password: Contraseña</pre>", "password: Passwort"),
    ("i18n in properties", "<pre>login.password: Mot de passe\nlogin.password.help=8 caractères\nform.password: Kennwort</pre>", "form.password: Kennwort"),
    # --- code of a page
    ("a script", "<script>var o={user:u,password:p4ssField,pwd:e.x1};password=q7;login({password:pw2value});</script>Bienvenue", "Bienvenue"),
    ("a style", "<style>.password:hover{color:#a1b2c3}input#password:focus1{}</style>Bienvenue", "Bienvenue"),
    ("a query", "<p>GET /login?user=u1&amp;db_password=:pass12x HTTP/1.1</p>", "HTTP/1.1"),
    ("an anchor", '<a href="#password:reset2">Aide</a>', "Aide"),
    # --- other words
    ("compass, passage", "<p>Passage : Pommeraye44! Compass: N0rth!x Bypass: v2!beta Secrétariat : Bat2!B</p>", "Pommeraye44!"),
    ("a pass to buy", "<p>Pass : 2jours/45€</p><p>Pass Navigo: zone1-5</p><p>Pass : Culture2019</p>", "zone1-5"),
    ("a score", "<p>Tests. Pass: 12/14 Fail: 2. Pass: 98.5%</p>", "12/14"),
    # --- written after the rules, to judge them
    ("a list of rules", "<p>Password: 1 uppercase, 1 lowercase, 1 number</p>", "1 uppercase"),
    ("a rule in words", "<p>Mot de passe : entre 6 et 12 caractères alphanumériques</p>", "alphanumériques"),
    ("a rule in signs", "<p>Mot de passe : 6 à 12 signes</p>", "6 à 12 signes"),
    ("an error beside a field", "<label for=p>Password:</label> <span class=err>Too short (min8)</span>", "min8"),
    ("a remark on the case", "<p>Password: Case-sensitive, A1b2</p>", "A1b2"),
    ("a ticket", "<p>Bug 1204 - Password: field2 is not cleared</p>", "field2"),
    ("a level", "<h3>Password: Level2 authentication</h3>", "Level2"),
    ("a reference", "<li>Mot de passe : cf. FAQ n°3</li>", "cf. FAQ"),
    ("a telephone", "<p>Réinitialiser le mot de passe : 0800123456</p>", "0800123456"),
    ("two factors", "<p>Password: 2-factor authentication</p><p>Password: 2-step</p>", "2-step"),
    ("algorithms", "<p>Password: PBKDF2/SHA512</p><p>Password: SHA256(salt)</p><p>Password: NTLMv2</p>", "NTLMv2"),
    ("new password", "<pre>password: &quot;Mot de passe&quot;\nnew_password: Nouveau2</pre>", "Nouveau2"),
    ("a price, a version", "<p>Mot de passe : €25/mois</p><p>Password: v1.2.3</p>", "€25/mois"),
    ("sizes of two fields", "<p>Username: 4-20chars Password: 6-20chars</p>", "6-20chars"),
    ("type hints", "<pre>+ password: Optional[str]\n- password: Union[str,None]\npassword: Buffer.from(x1)</pre>", "Buffer.from(x1)"),
    ("a shortcut", "<p>Windows password: Win+L</p>", "Win+L"),
    ("a number", "<p>Mot de passe : N°123A</p>", "N°123A"),
    ("GraphQL", "<pre>type User { id: ID! password: String! role2: Role }</pre>", "role2"),
    ("a rating, a standard", "<p>Password: 5/5 stars</p><p>Password: ISO27001</p>", "ISO27001"),
    ("a file", "<p>Password: chapter3.html</p>", "chapter3.html"),
    ("an address, in entities", "<p>Mot de passe : &eacute;crire &agrave; contact2@acme.fr</p>", "contact2@acme.fr"),
    ("a date and an hour", "<p>Password: 07/12/2018 14:03</p>", "07/12/2018"),
    ("names of Kubernetes", "<pre>secret: my-secret-name1\nsecretName: tls-secret2\n  secret: db-credentials-v2</pre>", "tls-secret2"),
    ("references of Kubernetes", "<pre>imagePullSecrets:\n  - name: regcred2\n  secret_key_ref: app-key-01</pre>", "app-key-01"),
    ("holes to fill", "<pre>client_secret: CLIENT_SECRET_2\nauth_token: AUTH_TOKEN_HERE_123456789</pre>", "CLIENT_SECRET_2"),
    ("a hash cut short", "<pre>password: $2y$10$xxxxxxxxxxxxxxxxxxxxxx</pre>", "$2y$10$xxxx"),
    ("errors printed", "<pre>[password] => Password is too short\n[confirm_password] => x1!abcd</pre>", "too short"),
    ("rules of Laravel", "<pre>['password'] => 'required|min:8'</pre>", "required|min:8"),
    ("passport", "<p>Passport number: AB12345</p><p>Password-protected: Yes2</p>", "AB12345"),
    ("idem", "<p>Mot de passe : idem2</p>", "idem2"),
]

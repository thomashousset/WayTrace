# WayTrace

[English](README.md) · **Français**

WayTrace lit les pages que la Wayback Machine a gardées d'un domaine et liste ce
qu'elles exposaient : e-mails, comptes, sous-domaines, clés, adresses internes,
fichiers, 73 catégories en tout. Chaque valeur est donnée avec la première et la
dernière fois qu'elle a été vue, les captures qui la montrent, et ce qu'elle est
devenue.

Il ne demande aucune clé d'API, et n'envoie rien au domaine que vous regardez.
Les pages viennent d'archive.org, et de Common Crawl si vous l'activez.

[![En ligne sur waytrace.org](https://img.shields.io/badge/live-waytrace.org-E87A48)](https://waytrace.org)
[![tests](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml/badge.svg)](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml)
![Licence MIT](https://img.shields.io/badge/license-MIT-blue)
![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue)

![Un rapport](docs/screenshots/report.png)

<sub>Un rapport sur un site qui n'existe pas, `acme-industries.example`, lu dans
une archive simulée : toutes les valeurs y sont inventées. Les images de cette
page sont prises hors ligne par [`tools/capture`](tools/capture).</sub>

Pour voir un rapport avant de scanner quoi que ce soit, ouvrez celui d'exemple
depuis l'accueil : un site fictif, des données inventées, toutes les vues et tous
les exports. Le guide (`/#/guide`) y suit une enquête.

## À quoi ressemble une trouvaille

Une ligne de l'export JSON Lines de ce rapport, mise en forme et raccourcie :

```json
{
  "category": "emails",
  "level": "PIVOT",
  "value": "camille.rousseau@acme-industries.example",
  "first_seen": "2009-03",
  "last_seen": "2022-05",
  "occurrences": 40,
  "presence": "removed",
  "presence_at": "2023-06-16",
  "proof_url": "https://web.archive.org/web/20230616213235/https://www.acme-industries.example/team",
  "source_url": "https://web.archive.org/web/20090323141016/http://intranet.acme-industries.example/"
}
```

Quarante des captures lues montrent l'adresse, de mars 2009 à mai 2022. Le
16 juin 2023, sa page a été relue sans elle. `source_url` ouvre la première
capture qui montre la valeur, `proof_url` celle qui établit ce qu'elle est
devenue.

Seul un sous-domaine connu par l'adresse d'une capture, sans page lue, n'a pas
ce lien. Ce qu'est une valeur, en revanche (une personne, un hôte, une
technologie), est reconnu par des règles, et les règles se trompent : ouvrez la
page avant de vous y fier.

## Démarrage rapide

```bash
git clone https://github.com/thomashousset/WayTrace && cd WayTrace
cp .env.example .env
docker compose up -d          # http://localhost:8000
```

Sans Docker :

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example ../.env
uvicorn main:app --no-proxy-headers     # http://localhost:8000
```

`--no-proxy-headers` laisse l'adresse du client à WayTrace, qui ne croit un
proxy que si vous dites qu'il y en a un (`TRUST_PROXY_HEADERS`). Pour travailler
sur le code, ajoutez `--reload`, ou lancez
`docker compose -f docker-compose.dev.yml up` ; le bouton de redémarrage de la
page Réglages ne marche pas dans ce mode.

Hébergé sur [waytrace.org](https://waytrace.org) si vous préférez ne rien
installer. La version auto-hébergée n'a pas de comptes ; elle a un plafond de
pages par scan que vous réglez ou retirez, et une page Réglages pour les
options de scan et d'archive.org.

Elle n'a pas de mot de passe non plus. Lancée comme ci-dessus, elle n'est
joignable que sur `127.0.0.1`, et ne répond qu'à `localhost` et aux adresses
IP. La joindre par un nom, derrière un proxy inverse ou depuis une autre
origine demande une ligne de `.env` à chaque fois, voir
[Mise à niveau](#mise-à-niveau) et
[SECURITY.md](SECURITY.md#running-your-own-instance).

## Utilisation

Ouvrez `http://localhost:8000`, tapez un domaine, cliquez sur Analyser. La page
suivante montre ce que contient l'archive, année par année, et laisse choisir la
profondeur, la période, les sous-domaines, les pages à écarter et les
catégories. Aucune page n'est téléchargée avant que vous lanciez le scan.

Un scan lit des pages HTML. Sur cette page, « Fichiers du site » (désactivé par
défaut) lui fait lire aussi les scripts, le `robots.txt` et les sitemaps gardés
par l'archive, où l'on trouve souvent des routes d'API et des hôtes internes.
Ils prennent la place de pages, une sur cinq au plus : archive.org ne reçoit pas
une requête de plus. Les bibliothèques connues et les paquets de tiers sont
écartés. Dans le rapport, `read_in:script` liste les valeurs données par un
script. En ligne de commande : `--site-files`.

| Profondeur | Captures lues |
|---|---|
| Rapide | 12 par an au plus, réparties régulièrement |
| Standard, par défaut | 50 par an au plus, réparties régulièrement |
| Complet | toutes celles que l'index liste : une par page et par mois |

Une profondeur qui demande plus que le plafond de l'instance ne peut pas être
choisie. Deux captures identiques à l'octet près, à la même adresse, ne sont
téléchargées qu'une fois : l'autre compte comme lue, à sa date. La page dit
combien de pages seront demandées, et combien de temps cela prend à peu près.

Ou pilotez-le en HTTP :

```bash
# Ce que contient l'archive, sans rien télécharger
curl -X POST localhost:8000/api/scan/preflight \
     -H 'Content-Type: application/json' \
     -d '{"domain":"example.com"}'

# Lancer un scan
curl -X POST localhost:8000/api/scan \
     -H 'Content-Type: application/json' \
     -d '{"domain":"example.com","config":{"depth":"quick","cap":400}}'

# Interroger, puis lire le rapport
curl localhost:8000/api/s/<url_id>
```

Les rapports s'exportent en JSON, en JSON Lines, en CSV, ou en un fichier HTML
qui s'ouvre hors ligne sans serveur dessous ; les adresses du site s'exportent
en CSV ou en texte. Le scan entier peut être enregistré dans un fichier
`.waytrace`, pour le garder après son expiration ou l'ouvrir dans un autre
WayTrace avec toutes ses vues et sans requête à archive.org (« Mes scans »,
« Ouvrir un fichier ») : le fichier n'est pas chiffré, et rien ne prouve ce que
dit un fichier qu'on vous donne
([docs/ARCHIVE_FORMAT.md](docs/ARCHIVE_FORMAT.md)). La page fait aussi un rapport des trouvailles que vous avez
retenues, avec leurs dates, leurs captures et vos notes (en Markdown ou sur
papier), et la même chose en paquet STIX 2.1 ou en événement MISP ; ceux-là sont
fabriqués dans votre navigateur. Référence complète des points d'entrée :
[docs/API.md](docs/API.md).

## Ligne de commande

Les mêmes scans, depuis un terminal et sans serveur : `python -m waytrace`,
lancé depuis `backend/` (ou par Docker, voir plus bas). La commande fait
tourner le pipeline du serveur dans le processus, avec les réglages de votre
`.env` et de la page Réglages, et enregistre dans la même base : l'interface
liste ce qu'elle a scanné. Le rapport va sur la sortie standard ou dans `-o`,
en JSON Lines (par défaut), JSON, CSV ou HTML autonome ; la progression va sur
la sortie d'erreur.

```bash
cd backend

# Ce que contient l'archive, et la durée d'un scan : ne lit que l'index
python -m waytrace preflight example.com

# Un scan rapide, une ligne JSON par trouvaille
python -m waytrace scan example.com --depth quick -o example.jsonl

# Les fuites seulement, encore là à la dernière capture de leur page, directement dans jq
python -m waytrace scan example.com --format jsonl \
  | jq -c 'select(.record == "finding" and .level == "LEAK" and .presence == "present")
           | {category, value, presence_at, proof_url}'

# Un sous-domaine, une période, deux catégories, en CSV
python -m waytrace scan example.com --include-subdomain shop.example.com \
  --from 2015-01 --to 2020-12 --category emails --category api_keys -o shop.csv

# Les scans déjà enregistrés, puis l'un d'eux en page autonome
python -m waytrace list
python -m waytrace export <url_id> -o report.html

# Ce qui a changé sur ses pages d'une capture à la suivante
python -m waytrace changes <url_id>
python -m waytrace changes <url_id> --page example.com/team

# Les scans qui ont cette adresse, ce compte, ce téléphone ou ce numéro d'entreprise
python -m waytrace search jeanne.martin@example.com

# Un scan enregistré dans un fichier, puis ouvert ailleurs
python -m waytrace export <url_id> -o example.waytrace
python -m waytrace import example.waytrace
```

Avec Docker : `docker compose run --rm -T waytrace python -m waytrace scan
example.com > example.jsonl` (`-T` garde la progression hors de la sortie
redirigée ; dans le conteneur, seul `/data` est accessible en écriture). Quand
le serveur tourne dans Docker, lancez la commande ainsi, et non depuis les
sources sur l'hôte : un conteneur et un processus de l'hôte ne partagent aucun
verrou, ils n'attendraient donc pas leur tour auprès d'archive.org et leurs
requêtes s'additionneraient. La commande avertit quand un serveur WayTrace qui
répond sur `127.0.0.1:8000` travaille dans une autre base que la sienne
(`WAYTRACE_SERVER_URL`, dans l'environnement et non dans `.env`, donne une autre
adresse, ou `off` pour ne pas vérifier) ; elle ne s'arrête jamais pour autant.

Un scan du même domaine enregistré depuis moins de `SCAN_RETENTION_DAYS` est
rendu au lieu de scanner à nouveau, quelles que soient ses options, avec un
avertissement quand elles diffèrent ; `--force` rescanne, de même qu'un scan
limité à certains sous-domaines ou lancé avec `--no-save`. `--no-save`
n'enregistre aucun scan en base (les refus d'archive.org et ses demandes de
ralentir y sont tout de même notés, sans le domaine). Ctrl-C annule ; avec
`--keep-partial`, il arrête le téléchargement et écrit ce qui a été lu. La commande n'a aucune option pour le
débit ou le parallélisme : elle passe par le même gouverneur, les mêmes pauses
et le même disjoncteur que le serveur, un scan à la fois, et deux commandes sur
une même machine attendent leur tour. Celle qui prend le tour reprend la pause
et le débit réduit qu'impose ce qu'archive.org a répondu à l'autre (le journal
d'incidents de la base), et le serveur fait de même à son démarrage. Code de retour : 0 complet, 1 échec,
2 entrée invalide, 3 partiel, 4 domaine refusé par archive.org, 5 archive.org
indisponible, 130 interrompu. Un fichier écrit avec `-o` n'est lisible que
par vous.

Depuis Python, avec `backend/` dans le chemin :

```python
import waytrace
report = waytrace.scan_domain_sync("example.com", depth="quick")   # ou : await waytrace.scan_domain(...)
for line in waytrace.jsonl_lines(report):
    ...
```

Chaque champ du rapport JSON et des JSON Lines, et ce qui est garanti stable,
est décrit dans [docs/SCHEMA.md](docs/SCHEMA.md) (en anglais).
`python -m waytrace --help` donne le reste.

## Ce qui est extrait

73 catégories. Tout porte `first_seen`, `last_seen` et `occurrences`, le nombre
de captures qui le montrent.

| | |
|---|---|
| **Identité** (11) | `emails` `persons` `phones` `addresses` `organizations` `social_profiles` `github_repos` `usernames` `bank_details` `messaging_handles` `gravatar_hashes` |
| **Infrastructure** (12) | `subdomains` `endpoints` `internal_ips` `hosting` `http_headers` `connection_strings` `directory_listings` `cdn_accounts` `cloud_resource_ids` `external_resources` `csp_sources` `related_domains` |
| **Fuites** (7) | `source_code_leaks` `url_credentials` `assigned_secrets` `error_messages` `server_paths` `sensitive_paths` `internal_hosts` |
| **Secrets** (7) | `api_keys` `jwt_tokens` `cloud_buckets` `crypto_addresses` `pgp_keys` `verification_tags` `adsense_ids` |
| **Technique et SaaS** (12) | `technologies` `js_urls` `payment_processors` `support_chat` `email_marketing` `mobile_apps` `captcha_providers` `auth_providers` `cms_components` `js_libraries` `baas_configs` `microsoft365_tenants` |
| **Traceurs** (5) | `analytics_trackers` `analytics_ids` `cookie_consent` `rss_feeds` `affiliate_ids` |
| **Signaux d'organisation** (5) | `bug_bounty_programs` `job_boards` `status_pages` `french_business_ids` `company_registrations` |
| **Canaux et partages** (4) | `invite_links` `shared_documents` `paste_and_file_hosting` `darknet_addresses` |
| **Contenu** (10) | `html_titles` `html_comments` `meta_info` `hidden_fields` `assets` `linked_documents` `outgoing_links` `iframe_sources` `favicons` `sitemaps_and_robots` |

La liste exacte est `ALL_CATEGORIES` dans
[`backend/services/extractor/finalize.py`](backend/services/extractor/finalize.py),
déclarée dans le registre des catégories
([`backend/services/extractor/registry.py`](backend/services/extractor/registry.py)).
`usernames`, `messaging_handles` et `bank_details` collectent des données
personnelles : elles restent vides sauf si l'instance règle
`PERSONAL_DATA_CATEGORIES=1`. `analytics_ids` est vide dans un rapport terminé :
ses trouvailles sont réunies à `analytics_trackers`. Les mots de passe trouvés
sont masqués. Les clés d'API ne le sont pas : elles sont montrées telles que la
page les portait.

Les trouvailles ont un de quatre niveaux, donnés ici comme dans l'interface,
puis comme dans les exports : **Fuites** (`LEAK`), ce que le propriétaire
n'avait pas prévu de publier ; **Pistes** (`PIVOT`), à suivre ; **Contexte**
(`CONTEXT`) ; **Décor** (`BACKGROUND`), listé sans jamais être mis en avant.

## Lire un rapport

Le dessin du haut a une couche par année : ce que le site a publié cette
année-là, et ce qu'il en restait ensuite. Cliquez une année, ou glissez sur
plusieurs, pour filtrer tout ce qui est dessous. Le champ de recherche accepte
des mots, des champs et des expressions (`cat:email`, `host:staging`,
`before:2012`, `-exclu`), et le bouton Syntaxe les liste.

Chaque valeur a un état et, quand l'archive permet de trancher, le jour et la
capture qui le montrent :

| État | Ce qu'il veut dire |
|---|---|
| Encore là | La dernière capture connue de sa page la montre, moins d'un an avant la dernière capture du domaine |
| Pas recapturée | De même, mais personne n'a capturé cette page depuis plus longtemps : la valeur y était ce jour-là |
| Retirée | Sa page a été relue plus tard sans elle, et rien de plus récent n'est resté non lu |
| Page disparue | Sa page répond depuis par 404 ou 410, ou redirige ailleurs |
| Non relue | Des captures plus récentes de sa page existent, et ce scan ne les a pas lues |
| Sans preuve | Rien dans l'archive ne permet de trancher |

Aucun ne dit ce qui est en ligne aujourd'hui : l'archive ne connaît que le jour
de sa dernière capture.

![La chronologie](docs/screenshots/activity.png)

La chronologie met les catégories côte à côte, année par année, et tient le
journal de chaque apparition et de chaque retrait, avec sa capture. Le dossier
garde dans votre navigateur ce que vous avez décidé de chaque trouvaille (à
vérifier, retenue, écartée, une note).

Une valeur qu'un autre de vos scans a aussi, sous un autre domaine, le dit : une
adresse, un compte, un numéro d'entreprise, l'empreinte d'un mot de passe. Sa
fiche donne le domaine, la période et l'état là-bas, et ouvre l'autre rapport
sur elle ; `scan:*` dans le champ de recherche les liste toutes. La page Mes
scans cherche une valeur dans tous les scans. Ce qui est comparé, et ce qui ne
l'est pas, est dans
[docs/SCHEMA.md](docs/SCHEMA.md#values-compared-between-scans) (en anglais).

La page Termes suivis, ouverte depuis Mes scans, garde les noms, e-mails,
téléphones, domaines et identifiants qui vous intéressent, par affaire. Chaque
rapport marque les trouvailles qui en contiennent un et dit lequel ; `terme:*`
les liste, et un bouton de la vue Texte des pages les cherche tous dans le texte
des pages archivées. La liste reste dans votre navigateur, qui compare lui-même :
aucun terme n'est envoyé au serveur. Des recherches peuvent aussi y être gardées
sous un nom et relancées sur n'importe quel rapport.

La vue Pages modifiées compare les captures lues de chaque page, d'une à la
suivante : les lignes retirées et ajoutées, entre quelles dates, et les
trouvailles parties avec elles. Une date, un compteur ou une ligne seulement
déplacée sont montrés, sans être comptés.

La vue Fiches réunit ce qui désigne la même personne ou le même compte, la même
organisation ou le même élément d'infrastructure (un compte publicitaire, un
bucket, un hôte), avec ses dates, ses pages et ses captures. Chaque trouvaille
d'une fiche dit pourquoi elle y est : le même identifiant, ou la parole d'une
page (les données structurées d'une personne, le texte d'un lien vers une
adresse). Deux noms qui se ressemblent sont seulement montrés côte à côte :
vous les réunissez ou non, et ce choix reste dans votre dossier.

## Fonctionnement

```
1. cdx.py         demander à l'index CDX d'archive.org quelles captures du domaine existent
2. sélection      la page de cadrage répartit son choix sur les années ; filters.py le
                  fait pour l'API et la ligne de commande, selon la note du chemin.
                  Une capture de chaque contenu est gardée (same_content.py)
3. scraper.py     télécharger en entier les pages retenues, sur des connexions
                  réutilisées, concurrence plafonnée, sous un régulateur AIMD qui
                  ralentit et met toutes les requêtes en pause quand archive.org
                  le demande
4. extractor/     73 catégories, expressions régulières et analyse DOM selectolax
5. presence.py    ce que chaque valeur est devenue, d'après les pages lues et l'index
```

FastAPI, SQLite, aiohttp, selectolax. Aucun cadriciel JavaScript et aucune
étape de compilation : l'interface, ce sont `index.html`, `styles.css`, `app.js`
et quelques modules à côté, servis tels quels. Détail dans [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Common Crawl, une seconde archive (éteinte par défaut)

Avec `COMMONCRAWL_ENABLED=true` (ou l'interrupteur de la page Réglages), un
scan peut lire [Common Crawl](https://commoncrawl.org) à la place de la
Wayback Machine, ou les deux réunies dans un même rapport (`"source"` dans la
requête de scan : voir [docs/API.md](docs/API.md)). Éteint, rien n'est jamais
demandé à Common Crawl.

Ce qu'il apporte : une archive indépendante d'archive.org (ses propres
serveurs, ses propres limites), les en-têtes HTTP complets de chaque réponse,
et des pages que la Wayback Machine n'a peut-être pas. Ce qu'il n'apporte
pas : c'est un échantillon du Web, pas l'archive de chaque site, si bien
qu'un domaine y a en général beaucoup moins de captures ; le lecteur prend
une collecte par an (la plus récente de chaque année), donc deux captures
d'une page peuvent être à un an d'écart ; la couverture commence en 2013 (les
collections plus anciennes sont dans un format que WayTrace ne lit pas) ; il
n'y a pas de relecture de page pour vérifier une trouvaille, seulement
l'enregistrement d'index. De connaissance générale, non vérifié ici : le robot
de Common Crawl respecte `robots.txt`, conserve surtout du HTML, et coupe les
contenus au-delà d'un mégaoctet environ.

Dans un rapport des deux archives, une capture compte une fois (une capture
Common Crawl d'une page et d'un mois que la sélection Wayback contient déjà
n'est pas téléchargée), les dates couvrent les deux, chaque trouvaille dit
quelle archive l'a vue (`sources`), et « Retiré » repose toujours sur les
seules captures Wayback. Common Crawl a ses propres régulateurs et
disjoncteurs, réglés lents : son serveur d'index ne reçoit qu'une connexion à
la fois d'une instance, et un ralentissement qu'il demande ne ralentit jamais
archive.org, ni l'inverse. L'allumer fait connaître à Common Crawl les
domaines consultés, avec l'adresse et le User-Agent de l'instance.

## Ce qui est envoyé, ce qui est conservé

- **À votre instance** : le domaine, dès que vous cliquez sur Analyser, avant
  même qu'un scan soit lancé ; puis les choix du scan.
- **À archive.org** : le domaine, pour lister ses captures, puis les pages
  choisies (ou des scripts, robots.txt et sitemaps à la place de certaines, si
  vous le demandez) et 16 icônes au plus. archive.org voit l'adresse de la machine où
  tourne WayTrace et un User-Agent : la version de WayTrace, `OPERATOR_CONTACT`
  ou l'adresse de ce projet, et un identifiant de l'instance qui ne change
  jamais. Common Crawl voit la même chose quand un scan le lit.
- **Conservé avec un scan** : le domaine, la date, les options, l'adresse IP qui
  l'a demandé, les trouvailles, les adresses du site, le texte de 600 pages au
  plus, les icônes, et un index des valeurs qui désignent quelqu'un ou quelque
  chose, qui dit ce que vos scans ont en commun (un secret n'y est que par son
  empreinte). Supprimés après `SCAN_RETENTION_DAYS` (14), ou tout de
  suite quand vous supprimez le scan.
- **Conservé à côté** : la liste des captures de chaque domaine consulté, même
  sans scan, 14 jours au plus, et supprimée avec le dernier scan du domaine ; le
  journal, `waytrace.log`, qui nomme ces domaines, aussi longtemps que les
  scans ; et ce qu'archive.org a refusé, 90 jours, sans le domaine une fois les
  scans de cette période supprimés.
- **Conservé seulement si vous l'activez** (`PAGE_CACHE_ENABLED`, désactivé par
  défaut) : les pages archivées elles-mêmes, entières et non chiffrées, avec les
  secrets et les données personnelles qu'elles contiennent, pour qu'un nouveau
  scan ne les redemande pas à archive.org. Elles disparaissent avec le dernier
  scan qui les a lues.
- **Importé d'un fichier** : ce que contient le fichier est conservé comme un
  scan fait ici, et disparaît de même. Un fichier que vous enregistrez est à
  supprimer par vous.
- **Dans le navigateur** : le thème, la langue, vos choix d'affichage d'un
  rapport, votre dossier, vos termes suivis et vos recherches enregistrées. Rien
  n'en est envoyé ; la page peut joindre le dossier à un fichier `.waytrace`
  qu'elle enregistre, dans votre navigateur, si vous cochez la case.

Sauf si vous le déplacez, tout est dans le dossier de la base (`/data` sous
Docker). Un lien suivi depuis un rapport est une visite de votre part : vers
web.archive.org, dont la relecture décide de ce qu'elle charge, ou vers un
service listé sous « Chercher ailleurs », à côté de ce qu'il apprend.

## Configuration

Les réglages sont dans `.env`. Ceux qui comptent :

| Variable | Dans `.env.example` | Rôle |
|---|---|---|
| `OPERATOR_CONTACT` | vide | Un e-mail ou une URL où archive.org peut vous joindre. Il va dans le User-Agent, et l'instance le publie dans `/.well-known/security.txt` |
| `MAX_CONCURRENT_SCRAPES` | `4` | Plafond de requêtes vers archive.org par scan |
| `ARCHIVE_GLOBAL_CONCURRENCY` | `3` | Plafond du processus, partagé par tous les scans |
| `ARCHIVE_RATE_MIN` | `20` | Plancher du débit adaptatif, en requêtes par minute |
| `ARCHIVE_RATE_MAX` | `80` | Plafond de ce débit. Un processus WayTrace n'envoie jamais plus de 120 requêtes par minute à archive.org, quoi que disent `.env` ou la page Réglages |
| `HOSTED_SNAPSHOT_CEILING` | `3000` | Plafond de captures par scan. `0` le désactive : un grand domaine est alors lu en entier, pendant des heures |
| `SCAN_TIMEOUT_SECONDS` | `3600` | Durée maximale d'un scan |
| `SCAN_RETENTION_DAYS` | `14` | Durée de conservation d'un scan terminé |
| `SCAN_IMPORT_ENABLED` | `1` | Ouvrir les scans enregistrés dans un fichier `.waytrace`. Toujours désactivé avec `CONFIG_PANEL_ENABLED=0` |
| `ALLOWED_HOSTS` | vide | Noms d'hôte auxquels l'instance répond, en plus de localhost et des adresses IP. `*.example.org` couvre les sous-domaines, `*` désactive la vérification |
| `TRUST_PROXY_HEADERS` | `0` | `1` quand un proxy inverse que vous maîtrisez pose `X-Real-IP` ou `X-Forwarded-For`. À `0`, ces en-têtes sont ignorés |
| `CORS_ORIGINS` | vide | Autres origines autorisées à appeler l'API depuis un navigateur |
| `COMMONCRAWL_ENABLED` | false | Propose Common Crawl comme seconde archive (voir plus haut). Ses réglages propres commencent par `CC_` |
| `DATABASE_URL` | non défini | Chemin SQLite. Non défini, la base se crée à la racine du dépôt |
| `PERSONAL_DATA_CATEGORIES` | `0` | `1` exécute les catégories qui collectent des données personnelles (`usernames`, `messaging_handles`, `bank_details`). Désactivé, un scan les laisse vides |

Liste complète dans [`.env.example`](.env.example), une ligne par réglage.

La page Réglages (`#/config`) modifie la plupart d'entre eux pendant que le
serveur tourne et conserve le changement d'un redémarrage à l'autre. Les autres
se règlent dans `.env` et demandent un redémarrage, dont `ALLOWED_HOSTS`,
`TRUST_PROXY_HEADERS`, `TRUST_CLOUDFLARE`, `CORS_ORIGINS`, `MAX_ACTIVE_PER_IP`,
`URL_INVENTORY_MAX`, `CDX_CACHE_MAX_MB`, `EXPOSE_API_DOCS`,
`MAX_REQUEST_BODY_BYTES`, `LOG_DIR` et `DATABASE_URL`.

## Mise à niveau

### Depuis la 3.0

Rien n'est à changer dans `.env`. À savoir :

- Si vous lancez uvicorn avec votre propre commande, ajoutez
  `--no-proxy-headers` : sans cela, uvicorn croit le `X-Forwarded-For` d'une
  requête venue de la même machine, quoi que dise `TRUST_PROXY_HEADERS`.
- Un débit de plus de 120 requêtes par minute, dans `.env` ou enregistré sur la
  page Réglages, est ramené à 120 au démarrage, avec une ligne dans le journal.
  `SNAPSHOT_CAP_MULTIPLIER`, qui ne changeait rien, a disparu et est ignoré.
- Face à un scan fait par la 3.0, certaines valeurs paraissent nouvelles sans
  l'être : les jetons JWT, écrits autrement, et une partie des liens et des
  documents, désormais connus par l'adresse où ils mènent. Le détail est dans
  [CHANGELOG.md](CHANGELOG.md), en anglais.

### Depuis la 2.4.1 ou une version antérieure

Une instance ouverte sur `http://localhost:8000`, ou sur une adresse IP,
fonctionne comme avant. Trois autres installations demandent chacune une ligne
dans `.env`, puis un redémarrage. Les messages ci-dessous sont ceux du serveur,
en anglais.

**Vous joignez l'instance par un nom** (`waytrace.lan`, un domaine à vous).
Posez `ALLOWED_HOSTS=waytrace.lan`. D'ici là, toute requête vers ce nom reçoit
un `400`, en texte brut :

```
Invalid Host header: this WayTrace instance does not answer to "waytrace.lan". If that is the address you reach it at (reverse proxy, custom domain), set ALLOWED_HOSTS=waytrace.lan in .env and restart.
```

**Un proxy inverse est placé devant.** Posez `TRUST_PROXY_HEADERS=1`, et
`ALLOWED_HOSTS` au nom que vous tapez dans le navigateur. L'adresse du client
est alors lue dans la dernière entrée de `X-Forwarded-For`, que le proxy doit
compléter (nginx : `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`),
et dans `X-Real-IP` seulement en son absence. Sans le premier,
rien n'échoue tout de suite : `X-Real-IP` et `X-Forwarded-For` sont ignorés,
donc chaque visiteur compte pour l'adresse du proxy, et dès que
`MAX_ACTIVE_PER_IP` scans (2) sont en cours, le suivant, d'où qu'il vienne,
reçoit un `429` :

```json
{"detail": {"error": "per_ip_limit", "limit": 2, "message": "You already have the maximum number of scans in flight from this connection."}}
```

Le journal dit pourquoi, une fois, au premier scan soumis à travers le proxy :

```
A request carries X-Real-IP / X-Forwarded-For but TRUST_PROXY_HEADERS is off, so the header is ignored. If a reverse proxy you control sets it, set TRUST_PROXY_HEADERS=1: until then every visitor shares the proxy's address and the per-IP scan cap with it.
```

**L'interface est servie depuis une autre origine que l'API** (votre propre
interface, un serveur de développement sur un autre port). Posez
`CORS_ORIGINS=http://localhost:5173`, avec l'origine de cette page. D'ici là,
le navigateur refuse de remettre à la page les réponses de l'API, et une
requête qui modifie quelque chose (`POST`, `PUT`, `DELETE`) reçoit un `403` :

```json
{"detail": {"error": "cross_origin", "message": "Cross-origin request refused. If the page you are on is this instance's own address, add its host name to ALLOWED_HOSTS. For any other address that may call the API (another site, a non-standard port), add its origin to CORS_ORIGINS."}}
```

Une origine listée peut scanner, lire et supprimer. Elle ne peut pas enregistrer
un changement de la page Réglages (`PUT`) : ouvrez pour cela l'instance à sa
propre adresse.

`curl` et les scripts ne sont pas concernés : une requête sans en-tête
`Origin` ni `Sec-Fetch-Site` ne vient pas d'une page web.

Un `.env` copié d'un ancien `.env.example` contient encore
`ARCHIVE_RATE_MIN=60`. Il continue de fonctionner, avec un plancher de
40 requêtes par minute (la moitié du plafond) au lieu de 20 : passez la ligne
à `20` pour avoir la nouvelle valeur par défaut.

## Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest tests -q
```

La suite n'envoie rien sur le réseau. Le reste est dans
[CONTRIBUTING.md](CONTRIBUTING.md), en anglais.

## Cadre légal

WayTrace lit des archives publiques. Il n'envoie rien au domaine que vous
regardez, et il ne peut rien voir qu'elles n'aient déjà publié. Cela ne
rend pas pour autant libre d'usage tout ce qu'il fait remonter : une page
archivée peut contenir des données personnelles, et ce que vous avez le droit
d'en faire relève du droit applicable chez vous, pas de cet outil.

Utilisez-le sur des domaines qui vous appartiennent, ou dans le cadre d'un
mandat, ou sur des sujets où l'intérêt public est réel. Ne l'utilisez pas pour
profiler des personnes privées.

## Auteur

Écrit et maintenu par [Thomas Housset](https://thomashousset.com/).

Les bugs et les idées sont les bienvenus en issues. Pour tout ce qui touche à
la sécurité, lisez d'abord [SECURITY.md](SECURITY.md) : tester waytrace.org
lui-même mérite un mot au préalable, et les raisons y sont expliquées.

## Licence

MIT. Voir [LICENSE](LICENSE).

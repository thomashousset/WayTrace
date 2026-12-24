# WayTrace

[English](README.md) · **Français**

Reconstruire ce qu'un domaine a publié, puis effacé, à partir des pages que la
Wayback Machine a conservées. 71 catégories de trouvailles, chacune datée du
mois où elle est apparue et du mois où elle a été vue pour la dernière fois.

**Aucune clé d'API. Aucun trafic vers la cible.** Tout vient d'archive.org.

[![En ligne sur waytrace.org](https://img.shields.io/badge/live-waytrace.org-E87A48)](https://waytrace.org)
[![tests](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml/badge.svg)](https://github.com/thomashousset/WayTrace/actions/workflows/ci.yml)
![Licence MIT](https://img.shields.io/badge/license-MIT-blue)
![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue)

![Le rapport](docs/screenshots/report.png)

<sub>Capture prise sur waytrace.org. Les deux boutons flottants en bas à droite
sont propres à la version hébergée et absents de la version auto-hébergée.</sub>

## À quoi ressemble une trouvaille

Un scan réel de `compaq.com`, entreprise absorbée par HP en 2002. 199 pages archivées
lues, 1931 trouvailles, dont 28 encore présentes dans la capture la plus
récente.

```json
{
  "path": "/alphaserver/site_index.html",
  "first_seen": "2001-04",
  "last_seen": "2016-04",
  "occurrences": 97,
  "source_url": "https://web.archive.org/web/20010405141733/http://www.compaq.com:80/..."
}
```

```json
{
  "value": "openvms.compaq.com",
  "first_seen": "2000-06",
  "last_seen": "2009-10",
  "occurrences": 60,
  "source": "html",
  "source_url": "https://web.archive.org/web/20000620181347/http://www.compaq.com:80/..."
}
```

Chaque trouvaille porte la page archivée d'où elle vient, donc toute
affirmation peut être ouverte et vérifiée. Rien n'est déduit.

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
installer. La version auto-hébergée n'a pas de comptes, un plafond de captures
par scan que vous réglez ou retirez vous-même, et une page Réglages pour les
options de scan et d'archive.org.

Elle n'a pas de mot de passe non plus. Lancée comme ci-dessus, elle n'est
joignable que sur `127.0.0.1`, et ne répond qu'à `localhost` et aux adresses
IP. La joindre par un nom, derrière un proxy inverse ou depuis une autre
origine demande une ligne de `.env` à chaque fois, voir
[Mise à niveau](#mise-à-niveau) et
[SECURITY.md](SECURITY.md#running-your-own-instance).

## Utilisation

Ouvrez `http://localhost:8000`, tapez un domaine, cliquez sur Scan. Appuyez
plutôt sur Entrée pour choisir les sous-domaines, une période et une densité
de captures avant de lancer.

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

Les rapports s'exportent en JSON, en CSV, ou en un fichier HTML autonome qui
s'ouvre hors ligne sans serveur dessous. Référence complète des points
d'entrée : [docs/API.md](docs/API.md).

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
```

Avec Docker : `docker compose run --rm -T waytrace python -m waytrace scan
example.com > example.jsonl` (`-T` garde la progression hors de la sortie
redirigée ; dans le conteneur, seul `/data` est accessible en écriture). Quand
le serveur tourne dans Docker, lancez la commande ainsi, et non depuis les
sources sur l'hôte : un conteneur et un processus de l'hôte ne partagent aucun
verrou, ils n'attendraient donc pas leur tour auprès d'archive.org et leurs
requêtes s'additionneraient. La commande avertit quand un serveur WayTrace qui
répond sur `127.0.0.1:8000` travaille dans une autre base que la sienne
(`WAYTRACE_SERVER_URL` donne une autre adresse, `off` coupe la vérification) ;
elle ne s'arrête jamais pour autant.

Un scan du même domaine enregistré depuis moins de `SCAN_RETENTION_DAYS` est
rendu au lieu de scanner à nouveau, quelles que soient ses options, avec un
avertissement quand elles diffèrent (`--force` rescanne), `--no-save`
n'enregistre aucun scan en base (les refus d'archive.org et ses demandes de
ralentir y sont tout de même notés, sans le domaine), et Ctrl-C annule ; avec `--keep-partial`, il arrête le
téléchargement et écrit ce qui a été lu. La commande n'a aucune option pour le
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

71 catégories. Tout porte `first_seen`, `last_seen` et `occurrences`.

| | |
|---|---|
| **Identité** (11) | `emails` `persons` `phones` `addresses` `organizations` `social_profiles` `github_repos` `usernames` `bank_details` `messaging_handles` `gravatar_hashes` |
| **Infrastructure** (12) | `subdomains` `endpoints` `internal_ips` `hosting` `http_headers` `connection_strings` `directory_listings` `cdn_accounts` `cloud_resource_ids` `external_resources` `csp_sources` `related_domains` |
| **Fuites** (6) | `source_code_leaks` `url_credentials` `assigned_secrets` `error_messages` `server_paths` `sensitive_paths` |
| **Secrets** (7) | `api_keys` `jwt_tokens` `cloud_buckets` `crypto_addresses` `pgp_keys` `verification_tags` `adsense_ids` |
| **Technique et SaaS** (12) | `technologies` `js_urls` `payment_processors` `support_chat` `email_marketing` `mobile_apps` `captcha_providers` `auth_providers` `cms_components` `js_libraries` `baas_configs` `microsoft365_tenants` |
| **Traceurs** (5) | `analytics_trackers` `analytics_ids` `cookie_consent` `rss_feeds` `affiliate_ids` |
| **Signaux d'organisation** (4) | `bug_bounty_programs` `job_boards` `status_pages` `french_business_ids` |
| **Canaux et partages** (4) | `invite_links` `shared_documents` `paste_and_file_hosting` `darknet_addresses` |
| **Contenu** (10) | `html_titles` `html_comments` `meta_info` `hidden_fields` `assets` `linked_documents` `outgoing_links` `iframe_sources` `favicons` `sitemaps_and_robots` |

La liste exacte est `ALL_CATEGORIES` dans
[`backend/services/extractor/finalize.py`](backend/services/extractor/finalize.py),
déclarée dans le registre des catégories
([`backend/services/extractor/registry.py`](backend/services/extractor/registry.py)).
`usernames`, `messaging_handles` et `bank_details` collectent des données
personnelles : elles restent vides sauf si l'instance règle
`PERSONAL_DATA_CATEGORIES=1`. Le mot de passe d'un identifiant écrit dans une
URL est masqué dans toutes les catégories.

Les trouvailles sont classées en quatre niveaux : **LEAK** pour une exposition
que le propriétaire n'avait pas prévu de publier, **PIVOT** pour une piste à
suivre, **CONTEXT** pour le contexte, **BACKGROUND** pour tout ce qui est
listé sans jamais être mis en avant.

## Lire un rapport

![Activité dans le temps](docs/screenshots/activity.png)

La vue Activité place les catégories sur un axe de temps commun et marque le
mois où chaque valeur est apparue et celui où elle a cessé. **Vu en** (le
dernier mois du scan) signifie qu'une valeur atteint la capture la plus
récente que ce scan a regardée, ce qui n'est pas la même chose qu'être en
ligne aujourd'hui. **Retiré** est plus fort : chaque page qui portait la
valeur a été archivée de nouveau plus tard, et lue sans elle. Une valeur
simplement plus revue n'emporte pas cette affirmation.

## Fonctionnement

```
1. cdx.py         demander à l'index CDX d'archive.org quelles captures HTML existent
2. filters.py     noter les chemins par valeur OSINT, répartir la sélection sur les
                  années, écarter les captures dont l'empreinte est déjà prise
3. scraper.py     télécharger en entier les pages retenues, sur des connexions
                  réutilisées, concurrence plafonnée, sous un régulateur AIMD qui
                  ralentit et met toutes les requêtes en pause quand archive.org
                  le demande
4. extractor/     70 modules de catégorie, expressions régulières et analyse DOM selectolax
```

FastAPI, SQLite, aiohttp, selectolax. Aucun cadriciel JavaScript et aucune
étape de compilation : l'interface, ce sont `index.html`, `app.js` et
`styles.css`, servis tels quels. Détail dans [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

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

## Configuration

Tout est dans `.env`. Celles qui comptent :

| Variable | Dans `.env.example` | Rôle |
|---|---|---|
| `MAX_CONCURRENT_SCRAPES` | `4` | Plafond de requêtes vers archive.org par scan |
| `ARCHIVE_GLOBAL_CONCURRENCY` | `3` | Plafond du processus, partagé par tous les scans |
| `ARCHIVE_RATE_MIN` | `20` | Plancher du débit adaptatif, en requêtes par minute. Il valait `60`, ce qui ne laissait presque rien à réduire après un refus |
| `ARCHIVE_RATE_MAX` | `80` | Plafond de ce débit. WayTrace n'envoie jamais plus de 120 requêtes par minute à archive.org, quoi que disent `.env` ou la page Réglages |
| `HOSTED_SNAPSHOT_CEILING` | `3000` | Plafond de captures par scan. `0` le désactive : un grand domaine est alors lu en entier, pendant des heures |
| `SCAN_TIMEOUT_SECONDS` | `3600` | Durée maximale d'un scan |
| `SCAN_RETENTION_DAYS` | `14` | Durée de conservation d'un scan terminé |
| `ALLOWED_HOSTS` | vide | Noms d'hôte auxquels l'instance répond, en plus de localhost et des adresses IP. `*.example.org` couvre les sous-domaines, `*` désactive la vérification |
| `TRUST_PROXY_HEADERS` | `0` | `1` quand un proxy inverse que vous maîtrisez pose `X-Real-IP` ou `X-Forwarded-For`. À `0`, ces en-têtes sont ignorés |
| `CORS_ORIGINS` | vide | Autres origines autorisées à appeler l'API depuis un navigateur. La valeur par défaut était `http://localhost:5173,http://localhost:3000` |
| `COMMONCRAWL_ENABLED` | false | Propose Common Crawl comme seconde archive (voir plus haut). Ses réglages propres commencent par `CC_` |
| `DATABASE_URL` | non défini | Chemin SQLite. Non défini, la base se crée à la racine du dépôt |
| `PERSONAL_DATA_CATEGORIES` | `0` | `1` exécute les catégories qui collectent des données personnelles (`usernames`, `messaging_handles`, `bank_details`). Désactivé, un scan les laisse vides |

Liste complète dans [`.env.example`](.env.example), une ligne par réglage.

La page Réglages (`#/config`) modifie la plupart d'entre eux pendant que le
serveur tourne et conserve le changement d'un redémarrage à l'autre. Trois
sont lus une seule fois, au démarrage du serveur, et ne se règlent que dans
`.env` : `CORS_ORIGINS`, `EXPOSE_API_DOCS` et `MAX_REQUEST_BODY_BYTES`. La
page Réglages les proposait, et une valeur enregistrée là n'était jamais
appliquée.

## Mise à niveau

En venant de la 2.4.1 ou d'une version antérieure : une instance ouverte sur
`http://localhost:8000`, ou sur une adresse IP, fonctionne comme avant. Trois
autres installations demandent chacune une ligne dans `.env`, puis un
redémarrage. Les messages ci-dessous sont ceux du serveur, en anglais.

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

`curl` et les scripts ne sont pas concernés : une requête sans en-tête
`Origin` ni `Sec-Fetch-Site` ne vient pas d'une page web.

Un `.env` copié d'un ancien `.env.example` contient encore
`ARCHIVE_RATE_MIN=60`. Il continue de fonctionner, avec un plancher de
40 requêtes par minute (la moitié du plafond) au lieu de 20 : passez la ligne
à `20` pour avoir la nouvelle valeur par défaut.

## Tests

```bash
cd backend && python -m pytest tests/ -q
```

## Cadre légal

WayTrace lit une archive publique. Il n'envoie rien au domaine que vous
regardez, et il ne peut rien voir qu'archive.org n'ait déjà publié. Cela ne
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

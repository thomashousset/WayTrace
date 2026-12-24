# Security policy

## Reporting something you found

Use **"Report a vulnerability"** on this repository's Security tab. It opens a
private thread with the maintainer and nothing is public until there is
something to publish.

If you would rather email, the address is published at
`https://waytrace.org/.well-known/security.txt`. It is not written here on
purpose: this file ships inside every self-hosted copy, and the contact for
your own install is you, not the person who runs waytrace.org.

Please do not open a public issue for a suspected vulnerability.

There is no bounty. The project is free and unfunded. What there is: an answer
from a person, and credit under whatever name you prefer.

## Testing

**Your own install: go ahead.** Clone it, run it, break it, that is what the
code is for. Nothing you do there affects anyone else.

**waytrace.org: please ask first.** Say what you want to look at and where you
will be testing from, and we will agree a scope before you start.

The reason is not secrecy, and it is not that anything here is fragile. It is
what sits on that server. The scans on it are investigations in progress, run
by journalists and researchers, and a report link is a capability: whoever
holds it sees who was being looked into. A scan that dies because the queue was
being hammered is somebody's work lost. That data is not mine to gamble with,
so I would rather know.

There is also a practical side. Unannounced, I cannot tell your testing apart
from an attack, so I have to treat it as one: reading logs at midnight, warning
users, tightening limits that then get in everyone's way. Announced, I can
watch while you work, tell the affected people that nothing is wrong, and read
what you find as a finding instead of an incident.

## In scope

The code in this repository, and waytrace.org once a scope is agreed.

What is actually interesting here: authentication and session handling, reading
or altering another account's scans or reports, injection of any kind, anything
that lets one user affect another's scan, and the handling of the data a scan
produces.

## Out of scope

Please do not send these, they will be closed without much of an answer:

- Load generation, denial of service, volumetric or stress testing of any kind.
- Anything aimed at archive.org. It is a third party this project only reads
  from, and it owes you nothing.
- Raw scanner output with no demonstrated impact, and reports where the proof
  of concept does not run.
- Missing headers, TLS configuration grades, SPF and DMARC observations, and
  similar hardening notes with no exploit path attached.
- Findings that require a compromised device, a malicious browser extension, or
  physical access.
- Content found inside somebody's scan results. That is archived material from
  the open web, not a vulnerability in this tool.

## Running your own instance

WayTrace has no accounts. Whoever can reach its port can read every scan,
delete them, change the settings and restart the server. It is built to run on
your own machine, and the shipped `docker-compose.yml` publishes the port on
`127.0.0.1` only. Keep it that way. To share an instance, put it behind a
reverse proxy that asks for a password; nothing in WayTrace will do that for
you.

A local instance still has to be protected from the web pages you visit while
it runs. Three checks do that, and each has a setting in `.env`:

- **Host names (`ALLOWED_HOSTS`).** A request is answered only if its `Host`
  header is `localhost`, a literal IP address, a host named in `CORS_ORIGINS`,
  or a name listed in `ALLOWED_HOSTS`. Anything else gets
  `400 Invalid Host header`. This is what defeats DNS rebinding, where a page
  points a domain it controls at `127.0.0.1` to be treated as the instance's
  own origin. If you reach your instance through a name of its own (reverse
  proxy, custom domain, `waytrace.lan`), declare it:
  `ALLOWED_HOSTS=waytrace.example.org`. Several names are separated by commas,
  `*.example.org` covers subdomains, and `*` switches the check off.
- **Cross-origin writes.** A `POST`, `PUT` or `DELETE` sent by a page from
  another origin is refused with `403` (`cross_origin`), so a site you visit
  cannot start a scan, delete a report, change the settings or restart the
  server. The interface itself and clients that are not browsers (curl,
  scripts) are unaffected. An origin listed in `CORS_ORIGINS` may scan, read,
  delete and restart the server; a browser does not let it save a setting
  (`PUT`).
- **Proxy headers (`TRUST_PROXY_HEADERS`).** `X-Real-IP` and `X-Forwarded-For`
  are ignored unless you set `TRUST_PROXY_HEADERS=1`, because without a proxy
  in front anybody can type them and get around the per-address scan limit.
  Set it when a reverse proxy you control sets one of those headers; if you do
  not, every visitor is counted as the proxy. The client is read from the last
  entry of `X-Forwarded-For`, the one the proxy appends, and from `X-Real-IP`
  only when there is no `X-Forwarded-For`: the proxy must append to the first
  (Caddy, Traefik, HAProxy and Apache do; with nginx,
  `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`), or a
  client can choose its own address.

With the compose files shipped here, the container runs as an unprivileged user
with no capabilities, on a read-only root filesystem; it writes to the `/data`
volume, and to a `/tmp` held in memory. Started with a plain `docker run`, it
is still an unprivileged user, and the rest is for you to ask for
(`--read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges`).

One WayTrace at a time talks to archive.org from a machine: processes take
turns on a lock file beside the database and on one in the temporary
directory. A server in a container and the command line run from the sources
on the host have neither in common (the database is in the `/data` volume, the
temporary directory is the container's own), so both would send at their full
rate from the same address, above the rate measured as archive.org's refusal
point. With the server in Docker, run the command line in its container
(`docker compose run --rm -T waytrace python -m waytrace ...`). The command
warns when it finds a WayTrace server on `127.0.0.1:8000` working in another
database; it does not stop, since it cannot tell whether that server shares
the second lock.

The instance keeps a log, `waytrace.log` (`LOG_DIR`), which names the domains
looked up, those only previewed included. One file a day, deleted after
`SCAN_RETENTION_DAYS`, like the scans; with `0` nothing is ever deleted.
Deleting a scan by hand removes the scan at once, with its values in the index
the scans are compared by, and the cached index of its
domain with the last scan of it, not the lines of the log about it: they go at
the end of that period. The index of a domain only previewed stays 14 days at
most. What archive.org refused is kept 90 days, without the domain once the
scans of that time are gone. The log holds neither the address of a visitor nor
the link of a scan; uvicorn started by hand prints both on its terminal
(`--no-access-log` stops that, and the image has it). The
[README](README.md#what-is-sent-what-is-kept) lists everything that is sent and
kept.

With `PAGE_CACHE_ENABLED` set (it is off by default), the archived pages
themselves stay in a `page-cache` folder beside the database, secrets and
personal data included, in files only the account that runs WayTrace can read,
not encrypted. Each goes with the last scan that read it, and
`SCAN_RETENTION_DAYS` after its download at the latest. The setting is ignored
where `CONFIG_PANEL_ENABLED=0`; anyone who reaches the Settings page of an
instance that has one can switch it on, like any other setting.

A scan can be opened from a file (`.waytrace`), which is treated as hostile: it is
read as a stream with a bound on everything that grows, every field is checked
against a closed description, it is stored under a new id or not at all, and the
report says that nothing proves its content. The interface also escapes it like
any archived page. `SCAN_IMPORT_ENABLED=0` turns it off, and it is always off
where `CONFIG_PANEL_ENABLED=0`. Such a file is not encrypted and holds the
secrets, the personal data and the page texts of the scan, but not its id
([docs/ARCHIVE_FORMAT.md](docs/ARCHIVE_FORMAT.md)).

What these checks do not give you: authentication. A scan link is a
capability, and whoever holds it can read the report and delete it. An exported
report (HTML, JSON, JSON Lines) contains the id that makes that link: whoever
receives the file and can reach the instance can do the same. Reports also
contain what the archived pages contained, including credentials that were
published by mistake. Treat a link, and an exported report, like the
investigation notes they are.

`OPERATOR_CONTACT`, when set, is public: the instance serves it in
`/.well-known/security.txt`, and archive.org reads it in every request.

## What to expect

An acknowledgement within 5 days and a real assessment within 14. Fix timing
depends on severity and on one person's week. Whatever happens, you will be
told where it stands rather than left in silence.

## Safe harbour

If you follow this policy, report promptly, keep to the agreed scope, and do
not access, modify or retain anyone else's data, then your work is authorised
and no action will be taken over it. If you are unsure whether something is in
scope, ask before you try it.

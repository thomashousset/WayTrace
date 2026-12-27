# Upgrading

How to upgrade, in the [README](../README.md#upgrading). What follows is for an
instance that comes from an older version.

## From 3.0

Nothing has to change in `.env`. Worth knowing:

- If you start uvicorn with a command of your own, add `--no-proxy-headers`:
  without it, uvicorn believes the `X-Forwarded-For` of a request that comes
  from the same machine, whatever `TRUST_PROXY_HEADERS` says.
- A rate above 120 requests a minute, in `.env` or saved on the Settings page,
  is brought back to 120 at start, with a line in the log.
  `SNAPSHOT_CAP_MULTIPLIER`, which changed nothing, is gone and ignored.
- Compared with a scan made by 3.0, some values look new without being so: the
  JWT tokens, written another way, and some links and documents, now known by
  the address they lead to. [CHANGELOG.md](../CHANGELOG.md) has the details.

## From 2.4.1 or earlier

What is said above for 3.0 holds too. An instance opened at
`http://localhost:8000`, or at an IP address, works as before. Three other
setups each need a line in `.env`, then a restart (with Docker,
`docker compose up -d`, which reads `.env` again).

**You reach the instance by a name** (`waytrace.lan`, a domain of yours). Set
`ALLOWED_HOSTS=waytrace.lan`. Until then every request to that name is
answered `400`, in plain text:

```
Invalid Host header: this WayTrace instance does not answer to "waytrace.lan". If that is the address you reach it at (reverse proxy, custom domain), set ALLOWED_HOSTS=waytrace.lan in .env and restart.
```

**A reverse proxy sits in front.** Set `TRUST_PROXY_HEADERS=1`, and
`ALLOWED_HOSTS` to the name you browse to. The client address is then read
from the last entry of `X-Forwarded-For`, which the proxy must append (nginx:
`proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`), and from
`X-Real-IP` only when there is none. Without the first, nothing fails at
once: `X-Real-IP` and `X-Forwarded-For` are ignored, so every visitor counts
as the proxy's own address, and once `MAX_ACTIVE_PER_IP` scans (2) are in
flight the next one, whoever sends it, is answered `429`:

```json
{"detail": {"error": "per_ip_limit", "limit": 2, "message": "You already have the maximum number of scans in flight from this connection."}}
```

The log says why, once, at the first scan submitted through the proxy:

```
A request carries X-Real-IP / X-Forwarded-For but TRUST_PROXY_HEADERS is off, so the header is ignored. If a reverse proxy you control sets it, set TRUST_PROXY_HEADERS=1: until then every visitor shares the proxy's address and the per-IP scan cap with it.
```

**The interface is served from another origin than the API** (your own
frontend, a development server on another port). Set
`CORS_ORIGINS=http://localhost:5173`, with the origin of that page. Until then
the browser refuses to hand the API's answers to the page, and a request that
changes something (`POST`, `PUT`, `DELETE`) is answered `403`:

```json
{"detail": {"error": "cross_origin", "message": "Cross-origin request refused. If the page you are on is this instance's own address, add its host name to ALLOWED_HOSTS. For any other address that may call the API (another site, a non-standard port), add its origin to CORS_ORIGINS."}}
```

A listed origin can scan, read and delete. It cannot save a change of the
Settings page (`PUT`): open the instance at its own address for that.

`curl` and scripts are not affected: a request with neither an `Origin` nor a
`Sec-Fetch-Site` header does not come from a web page.

A `.env` copied from an older `.env.example` still carries
`ARCHIVE_RATE_MIN=60`. It keeps working, with a floor of 40 requests per
minute (half the ceiling) instead of 20: change the line to `20` to get the
new default.

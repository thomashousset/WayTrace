from pathlib import Path

from pydantic import Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo root, resolved from this file so it does not depend on the CWD uvicorn
# was started from (the README's manual quick start runs from backend/).
_REPO_ROOT = Path(__file__).resolve().parent.parent

# Env files loaded by the runtime `settings` singleton below: the repo-root
# .env always, plus a CWD-local .env which takes priority when it differs.
# Kept out of model_config so Settings() instantiated bare stays hermetic.
ENV_FILES = (_REPO_ROOT / ".env", Path(".env"))

# Single source of truth for the tool version, surfaced in the API (/api/health,
# OpenAPI) and injected into the frontend footer.
APP_VERSION = "3.3.0"


# The most requests WayTrace sends to archive.org in any minute, burst
# included, whatever .env or the Settings page say (services/archive_rate.py
# counts them). Refusals were met around 105 a minute while tuning; the
# default ceiling, ARCHIVE_RATE_MAX, stays at 80.
ARCHIVE_RATE_HARD_CAP = 120

# The lowest and highest value of the settings that decide how archive.org is
# treated. A value outside is brought back to the nearest one and said in the
# log (adjusted_settings): nothing used to check them, and a cooldown of 0
# asked an address that refuses connections 300 times in a row, a decrease
# factor of 2 made a 429 raise the rate.
ARCHIVE_BOUNDS: dict[str, tuple[float, float]] = {
    "archive_rate_per_minute": (1, ARCHIVE_RATE_HARD_CAP),
    "archive_rate_min": (1, ARCHIVE_RATE_HARD_CAP),
    "archive_rate_max": (1, ARCHIVE_RATE_HARD_CAP),
    "archive_rate_step": (1, 120),
    "archive_rate_increase_interval": (5, 3600),
    "archive_rate_decrease_factor": (0.05, 0.95),
    "archive_rate_burst": (1, 50),
    "archive_global_concurrency": (1, 50),
    "max_concurrent_scrapes": (1, 50),
    "archive_request_timeout": (5, 120),
    "archive_retry_count": (0, 3),
    "archive_hard_cooldown_base": (10, 3600),
    "archive_hard_cooldown_max": (60, 7200),
    "archive_hard_streak_reset": (60, 7200),
    "scrape_delay_min": (0.0, 10.0),
    "scrape_delay_max": (0.0, 15.0),
    "scrape_max_retries": (0, 10),
}
# The same for the disk space of the kept pages, which always has a bound.
PAGE_CACHE_MB_BOUNDS = (10, 100_000)
# Settings for which 0 does not mean "unlimited", with the lowest value they
# take: MAX_ACTIVE_TOTAL=0 left every scan queued without a word, and
# CLEANUP_INTERVAL_SECONDS=0 ran the cleanup without a pause. A floor only: a
# value above what the Settings page offers is kept as it is.
FLOORS: dict[str, int] = {
    "max_active_total": 1,
    "max_queue_total": 1,
    "scan_timeout_seconds": 60,
    "cleanup_interval_seconds": 60,
}
# setting -> (value found, value used), for the ones brought back.
adjusted_settings: dict[str, tuple[float, float]] = {}


# The levels the logger (loguru) accepts by name.
_LOG_LEVELS = frozenset({"TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"})


class Settings(BaseSettings):
    # extra="ignore": unknown env vars (e.g. a setting removed in a later
    # release that still lingers in someone's .env) are ignored instead of
    # crashing the boot, so upgrades never break on a stale .env.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Polite defaults for archive.org. archive.org throttles by DROPPING the TCP
    # connection well before it returns HTTP 429, so a low concurrency plus the
    # scraper's connection-error back-off (see services/scraper.py) is what keeps
    # a scan from cascading into hundreds of connection failures and getting the
    # server IP blocked. This is the PER-SCAN cap; archive_global_concurrency
    # caps the aggregate across all running scans.
    max_concurrent_scrapes: int = 4
    # Process-wide ceiling on simultaneous archive.org requests, shared by every
    # running scan, so N parallel scans never exceed this in flight. Kept low on
    # purpose: archive.org rate-limits by connection count, and staying at ~3 in
    # flight (with the delays below) keeps us under its throttling threshold so a
    # normal scan never trips the circuit breaker.
    archive_global_concurrency: int = 3
    # Process-wide archive.org request-rate governor (services/archive_rate.py).
    # The rate ADAPTS (AIMD, like TCP congestion control): it starts at
    # archive_rate_per_minute, creeps up by _step after _increase_interval
    # seconds with no connection-refusal, and HALVES on the first refusal, kept
    # within [_min, _max]. Bias is deliberately slow-up / fast-down so the server
    # IP is never pushed past archive.org's (dynamic, unpublished) tolerance.
    # archive_rate_per_minute is the STARTING rate; _max is the hard ceiling it
    # may probe up to. Values are requests per minute.
    archive_rate_per_minute: int = 75     # start: 1.25 req/s
    archive_rate_min: int = 20            # floor: 1 request every 3 s (was 60, which left a refusal nothing to cut: 75 -> 60)
    archive_rate_max: int = 80            # ceiling: ~1.33 req/s (below the ~105/min refusal point measured during tuning); never above ARCHIVE_RATE_HARD_CAP
    archive_rate_step: int = 15           # additive increase: +0.25 req/s per bump
    archive_rate_increase_interval: float = 90.0   # seconds clean before a bump
    archive_rate_decrease_factor: float = 0.5      # multiplicative decrease on a refusal
    archive_rate_burst: int = 6
    # Hard-block (connection-refusal) cooldown ESCALATION. A first refusal is
    # usually a temporary, rate-based reject that clears in seconds, so the first
    # pause is short; it only lengthens if refusals keep recurring close together
    # (the signature of a real block). cooldown = base * 2**streak, capped at max;
    # a quiet gap longer than _streak_reset resets the streak to 0.
    archive_hard_cooldown_base: int = 120     # 2 min: first hard-block pause
    archive_hard_cooldown_max: int = 1800     # 30 min: ceiling for repeated blocks
    archive_hard_streak_reset: int = 900      # 15 min quiet since last block = fresh incident

    # v2 public-mode queue caps. Scans are I/O-bound on archive.org; keep few
    # running at once so the aggregate archive.org load stays low (politeness,
    # not a memory limit) and extra scans queue rather than pile on. The global
    # rate limiter above is the real ceiling regardless of this, which is why
    # max_queue_total, the scans running and waiting together, can be high
    # (a waiting scan sends archive.org nothing): launch-day traffic queues
    # up instead of getting "service full" errors.
    # The per-IP cap is only an abuse net (kept high so CGNAT users are safe).
    max_active_total: int = 1
    max_queue_total: int = 100
    max_active_per_ip: int = 2
    # Hard ceiling on snapshots scanned per scan on the HOSTED service, to keep
    # archive.org load bounded and scans fast. The selection stays representative
    # (year-proportional). Set to 0 to disable the ceiling entirely — that's the
    # mode for a self-hosted / local install, which can scan a domain in full.
    hosted_snapshot_ceiling: int = 3000
    # Scans are kept (and thus reused by the already-scanned guardrail) for this
    # long. 14 days = a domain isn't re-scanned within two weeks.
    scan_retention_days: int = 14
    cleanup_interval_seconds: int = 3600
    # Optional demo scan. When set (EXAMPLE_SCAN_DOMAIN), a completed scan of
    # this domain is persisted with a far-future expiry (never purged by
    # retention) and /api/example-scan returns its url_id. Empty (the default),
    # it names the sample report every instance ships (services/demo.py).
    example_scan_domain: str = ""

    # Self-host instance personalization (first-run wizard + Settings panel).
    # All four are empty by default so a fresh instance behaves exactly as
    # before; the hosted service leaves them empty too. instance_name brands
    # the UI, operator_contact is folded into the archive.org User-Agent (see
    # services/identity.py), default_theme is applied before paint when the
    # browser has no saved theme, and default_categories (empty = all of them)
    # narrows extraction for scans submitted without an explicit set.
    instance_name: str = ""
    operator_contact: str = ""
    default_theme: str = ""
    default_categories: list[str] = Field(default_factory=list)
    # The categories that collect personal data (local account names,
    # messaging handles, bank details: registry.CategorySpec.personal) are
    # off unless this is set. Off, a scan lists them with nothing in them,
    # whatever default_categories or the scan asks for. A report can be
    # shared by its link; turning them on is the operator's call.
    personal_data_categories: bool = False

    # Self-host configuration panel (#/config + /api/config): edit the scan and
    # archive.org politeness settings from the UI, persisted in app_state.
    # Enabled on a self-hosted install; your machine, your rules.
    config_panel_enabled: bool = True

    # Build identity, baked into the image by the Dockerfile (WAYTRACE_COMMIT /
    # WAYTRACE_BUILT_AT build args) and surfaced by /api/health. Answering "what
    # exactly is running" should not require diffing checksums against git.
    # Empty when running from source, which is the honest answer there.
    waytrace_commit: str = ""
    waytrace_built_at: str = ""

    # Security: hide OpenAPI schema + Swagger UI by default in prod.
    # Set EXPOSE_API_DOCS=1 in dev/local for interactive exploration.
    expose_api_docs: bool = False

    # Only trust CF-Connecting-IP / X-Forwarded-For for the client IP when
    # Cloudflare actually sits in front. Off by default: a direct client could
    # otherwise forge its IP to dodge the per-IP caps. Set TRUST_CLOUDFLARE=1
    # only if Cloudflare fronts the app (it implies TRUST_PROXY_HEADERS).
    trust_cloudflare: bool = False
    # X-Real-IP / X-Forwarded-For are whatever the sender typed unless a reverse
    # proxy you control overwrites them, and the per-IP scan cap counts against
    # the address they carry. Off by default, so an instance reached directly
    # only ever believes the TCP peer. Set TRUST_PROXY_HEADERS=1 when a reverse
    # proxy (nginx, Caddy, Traefik) sits in front and sets one of them;
    # otherwise every visitor shares the proxy's address and the cap with it.
    trust_proxy_headers: bool = False

    # Reject request bodies larger than this (bytes) before reading them, so an
    # unauthenticated POST can't OOM the single worker. The largest legitimate
    # body is selected_snapshots (max 5000 small objects); 2 MB is ample.
    max_request_body_bytes: int = 2_000_000
    archive_request_timeout: int = 60
    # Retries of a failed capture-index request. The preflight and the scan
    # never retry more than three times, hence the bound; a lower value is
    # obeyed (routers/scan.py).
    archive_retry_count: int = 3
    scan_timeout_seconds: int = 3600
    # Wall-clock budget for the scrape phase. archive.org latency is erratic, so
    # rather than let a scan drag on (or hit the hard job timeout and lose
    # everything), once this many seconds elapse we stop scraping, keep the pages
    # already fetched ("fresh"), and let the pipeline extract that subset so the
    # scan still completes. 0 disables the budget: the scrape then runs until
    # done, but never past the scan timeout minus a short reserve
    # (_scrape_deadline in routers/scan.py), so a timeout keeps what it fetched.
    scrape_budget_seconds: int = 0
    scrape_delay_min: float = 0.5
    scrape_delay_max: float = 1.2
    scrape_max_retries: int = 3
    log_level: str = "INFO"
    # Both default to "" meaning "beside the database", which is the directory
    # every deployment already keeps (the /data volume under Docker). Before
    # that, both lived in the container's ephemeral layer: every rebuild wiped
    # the CDX cache and destroyed the only record of why a scan failed.
    cdx_cache_dir: str = ""
    log_dir: str = ""
    # Most disk space the cached capture indexes may take, in MB. Past it the
    # oldest files are deleted by the hourly cleanup (0 = no size bound). Age
    # is bounded separately: a cached index is kept as long as scans are, and
    # never more than 14 days (services/cdx.py).
    cdx_cache_max_mb: int = 200
    # Keep the pages read from archive.org on disk, so that scanning a domain
    # again does not ask for them twice (services/page_cache.py). Off: nothing
    # is written, and what was kept is deleted. The pages can hold secrets and
    # personal data: each goes with the last scan that read it, and never stays
    # longer than scans do. Ignored where the Settings page is switched off
    # (config_panel_enabled): such an instance is open to visitors.
    page_cache_enabled: bool = False
    # Most disk space they may take, in MB: past it the oldest are deleted.
    page_cache_max_mb: int = 500
    # Take the scans written in a file by another instance, or by this one
    # (services/scan_archive.py): from the page that lists the scans, POST
    # /api/import and the command line. Ignored where the Settings page is
    # switched off (config_panel_enabled): such an instance is open to
    # visitors, and a visitor's file is not to be opened there.
    scan_import_enabled: bool = True
    # Addresses kept in the URL inventory of a scan (services/url_inventory.py),
    # built from the capture index rows the scan already holds: no request is
    # added for it. Past this many, the least telling ones are left out (and
    # counted), in the order url_inventory.priority gives. 0 builds none. The
    # stored inventory weighs a few tens of bytes per address, compressed.
    url_inventory_max: int = 25_000

    # Common Crawl, a second archive a scan may read instead of, or as well
    # as, the Wayback Machine (services/commoncrawl.py, cc_fetch.py). Off by
    # default: off, nothing of it runs, the scan request refuses it, and not a
    # request leaves for Common Crawl. Its public index server is a small
    # shared machine that answers 503 when pushed, so everything below is set
    # low, with its own governors and breakers: what Common Crawl answers
    # never slows archive.org down, and the reverse. Rates are requests per
    # minute; each governor starts at *_rate_per_minute, may creep up to
    # *_rate_max, and halves on a 503, a 429 or a refusal.
    commoncrawl_enabled: bool = False
    # The capture index (index.commoncrawl.org): one connection at a time,
    # always, whatever is set here.
    cc_index_rate_per_minute: int = 20
    cc_index_rate_max: int = 30
    # The records (data.commoncrawl.org), one byte-range request each.
    cc_data_rate_per_minute: int = 60
    cc_data_rate_max: int = 120
    cc_data_concurrency: int = 2
    cc_request_timeout: int = 30
    cc_max_retries: int = 2
    # Crawls read per scan (the newest of each year in the scan's dates,
    # spread evenly past this many), and index pages per crawl (one page is
    # some 3000 captures, read spread over the crawl's pages).
    cc_max_crawls: int = 16
    cc_max_pages_per_crawl: int = 2
    # Records downloaded per scan, chosen year by year like the Wayback pages,
    # and every request a scan may send to Common Crawl, index and records,
    # retries included. Past the budget the scan stops asking and says so.
    cc_max_pages_per_scan: int = 300
    cc_request_budget: int = 400
    # How long the index may take: in a scan, and in a preflight, which
    # answers a waiting browser and reads the rest of the index later (what
    # it read is kept, crawl by crawl, and the scan starts from there).
    cc_index_deadline_seconds: int = 300
    cc_preflight_deadline_seconds: int = 45
    # A record larger than this, compressed, is not asked for. Common Crawl
    # cuts the payloads it stores at about a megabyte (general knowledge).
    cc_max_record_bytes: int = 5 * 1024 * 1024

    # CORS. Empty by default: the frontend is served by this same process, so
    # no other origin needs the API. The former default opened it to whatever
    # happened to run on localhost:5173 and localhost:3000 on the same machine.
    cors_origins: str = ""
    # Host names this instance answers to, comma-separated, on top of the ones
    # always accepted (localhost and literal IP addresses) and of the hosts
    # already named in CORS_ORIGINS. A request whose Host header is anything
    # else is refused (see _HostGuardMiddleware in main.py). "*.example.org"
    # covers subdomains; "*" switches the check off.
    allowed_hosts: str = ""

    # Database. Docker images pin DATABASE_URL=/data/waytrace.db explicitly
    # (Dockerfile + every compose file); this default only serves bare-metal
    # runs, where /data is not creatable, so it lands at the repo root.
    database_url: str = str(_REPO_ROOT / "waytrace.db")

    @field_validator("log_level", mode="before")
    @classmethod
    def _known_log_level(cls, v):
        # The logger knows its levels in capitals only, and refuses any other
        # spelling while main.py is being imported: "debug" in a .env stopped
        # the server from starting. An unknown level falls back to INFO.
        level = str(v or "").strip().upper()
        return level if level in _LOG_LEVELS else "INFO"

    @field_validator(*ARCHIVE_BOUNDS)
    @classmethod
    def _archive_bounds(cls, v, info: ValidationInfo):
        # Brought back and not refused: a .env that worked yesterday must not
        # stop the server from starting.
        low, high = ARCHIVE_BOUNDS[info.field_name]
        if low <= v <= high:
            return v
        used = type(v)(high if v > high else low)     # NaN: the lowest
        adjusted_settings[info.field_name] = (v, used)
        return used

    @field_validator("page_cache_max_mb")
    @classmethod
    def _page_cache_bounds(cls, v: int, info: ValidationInfo) -> int:
        low, high = PAGE_CACHE_MB_BOUNDS
        used = min(max(v, low), high)
        if used != v:
            adjusted_settings[info.field_name] = (v, used)
        return used

    @field_validator(*FLOORS)
    @classmethod
    def _floors(cls, v: int, info: ValidationInfo) -> int:
        low = FLOORS[info.field_name]
        if v >= low:
            return v
        adjusted_settings[info.field_name] = (v, low)
        return low

    @field_validator("cc_index_rate_per_minute", "cc_index_rate_max",
                     "cc_data_rate_per_minute", "cc_data_rate_max")
    @classmethod
    def _cc_rate_bounds(cls, v: int) -> int:
        # A rate of 0 would never hand out a token: refused, not slept on.
        if v < 1 or v > 600:
            raise ValueError("Common Crawl rates must be between 1 and 600 per minute")
        return v

    @field_validator("cc_data_concurrency")
    @classmethod
    def _cc_concurrency_bounds(cls, v: int) -> int:
        if v < 1 or v > 8:
            raise ValueError("cc_data_concurrency must be between 1 and 8")
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings(_env_file=ENV_FILES)

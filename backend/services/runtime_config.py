"""Self-host configuration panel: tunable registry + runtime overlay.

Overrides live in app_state under one JSON blob (``cfg_overrides``), are
re-applied at boot (load_overrides, called from the lifespan), and take effect
hot via setattr on the settings singleton. Two archive.org knobs are frozen at
boot into live objects and get a re-init hook instead (rate governor
reconfigured in place, global semaphore rebuild); a setting read once when
the server starts is flagged ``restart``.

Not every setting can be offered here. main.py builds the application while it
is being imported, before the stored overrides are loaded, and three settings
are consumed right there: CORS_ORIGINS (the CORS middleware and the two
request checks), EXPOSE_API_DOCS (the FastAPI constructor) and
MAX_REQUEST_BODY_BYTES (the body-size middleware). The panel used to list
them: the value was saved, shown as needing a restart, and never applied, by
a restart or otherwise. They are set in the environment only.

Risk zones are advisory only: green below ``orange``, orange below ``red``,
red beyond (direction ``below`` flips the comparison). Red means a real chance
archive.org hard-blocks the host IP. The request rate has a ceiling nothing
here goes past, config.ARCHIVE_RATE_HARD_CAP: a value saved above it by an
earlier version is brought back to it at start (load_overrides).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

from loguru import logger

from config import ARCHIVE_RATE_HARD_CAP, PAGE_CACHE_MB_BOUNDS, adjusted_settings, settings

_STATE_KEY = "cfg_overrides"


# Theme preset ids, kept in sync with THEME_PRESETS in frontend/app.js. The
# backend only needs the ids (to validate default_theme); the frontend owns the
# palettes. "" means the default theme (Échelle).
THEME_PRESET_IDS: tuple[str, ...] = (
    "ambre", "cyanotype", "microfilm", "truffe", "encre", "fjord", "retro", "vampire", "tokyo", "pastel", "mousse",
    "estampe", "solaire", "horizon", "sakura", "miel", "terminal", "neon",
    "lagon", "rouille", "bordeaux", "brume", "galerie",
)


@dataclass(frozen=True)
class Tunable:
    group: str                      # instance | archive | commoncrawl | selection | queue | advanced
    type: str                       # int | float | bool | str | choice | multichoice
    desc: str                       # short English description (frontend i18n)
    recommended: object = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str | None = None         # s, req/min, days, bytes...
    restart: bool = False           # frozen at boot, needs a restart
    hook: str | None = None         # rate_reset | sem_reset | ua_reset | page_cache
    risk: dict | None = None        # {"direction": "above"|"below", "orange": x, "red": y}
    choices: tuple = field(default_factory=tuple)
    infinite_at: object = None      # value that means "unlimited" (e.g. 0), shown as ∞


def _all_categories() -> tuple[str, ...]:
    # Called once while building TUNABLES below, so the extractor is imported
    # when this module loads. That is fine: the scan router already imports it,
    # and the import is cheap and side-effect-free.
    from services.extractor.finalize import ALL_CATEGORIES
    return tuple(ALL_CATEGORIES)


def _personal_setting_text() -> str:
    # The registry declares the categories it turns on, and this text with
    # them, in English and French (the French goes to the settings page with
    # the category names).
    from services.extractor.registry import PERSONAL_SETTING_TEXT
    return PERSONAL_SETTING_TEXT["en"]


TUNABLES: dict[str, Tunable] = {
    # --- instance & identity (self-host personalization) -------------------
    "instance_name": Tunable(
        "instance", "str", "Display name for this instance, shown in the header and page title. Empty uses plain WayTrace."),
    "operator_contact": Tunable(
        "instance", "str", "Optional email or URL sent to archive.org in the User-Agent so they can reach you, and published in /.well-known/security.txt. Empty uses the project URL.",
        hook="ua_reset"),
    "default_theme": Tunable(
        "instance", "choice", "Theme applied on first visit when the browser has no saved choice. Empty uses the default dark theme.",
        recommended="", choices=("",) + THEME_PRESET_IDS),
    "default_categories": Tunable(
        "instance", "multichoice", "Extraction categories run by default. Empty runs all of them; a subset makes this instance a focused scanner.",
        recommended=(), choices=_all_categories()),
    "personal_data_categories": Tunable(
        "instance", "bool", _personal_setting_text(), recommended=False),
    # --- archive.org politeness -------------------------------------------
    "archive_rate_per_minute": Tunable(
        "archive", "int", "Requests per minute to archive.org at the start; WayTrace then adjusts the rate to the answers.",
        recommended=75, min=1, max=ARCHIVE_RATE_HARD_CAP, unit="req/min", hook="rate_reset",
        risk={"direction": "above", "orange": 80, "red": 105}),
    "archive_rate_min": Tunable(
        "archive", "int", "Lowest rate WayTrace may slow down to.",
        recommended=20, min=1, max=ARCHIVE_RATE_HARD_CAP, unit="req/min",
        risk={"direction": "above", "orange": 80, "red": 105}),
    "archive_rate_max": Tunable(
        "archive", "int", "Highest rate WayTrace may speed up to.",
        recommended=80, min=1, max=ARCHIVE_RATE_HARD_CAP, unit="req/min",
        risk={"direction": "above", "orange": 80, "red": 105}),
    "archive_rate_step": Tunable(
        "archive", "int", "Rate added after a period without refusal.",
        recommended=15, min=1, max=120, unit="req/min"),
    "archive_rate_increase_interval": Tunable(
        "archive", "float", "Time without refusal before the rate goes up.",
        recommended=90.0, min=5, max=3600, unit="s",
        risk={"direction": "below", "orange": 30, "red": 10}),
    "archive_rate_decrease_factor": Tunable(
        "archive", "float", "Factor the rate is multiplied by after a refusal.",
        recommended=0.5, min=0.05, max=0.95, step=0.05),
    "archive_rate_burst": Tunable(
        "archive", "int", "Requests that may leave at once, before the rate applies.",
        recommended=6, min=1, max=50, hook="rate_reset",
        risk={"direction": "above", "orange": 12, "red": 25}),
    "archive_global_concurrency": Tunable(
        "archive", "int", "Simultaneous archive.org connections, all scans combined.",
        recommended=3, min=1, max=50, hook="sem_reset",
        risk={"direction": "above", "orange": 6, "red": 12}),
    "max_concurrent_scrapes": Tunable(
        "archive", "int", "Parallel downloads within a single scan.",
        recommended=4, min=1, max=50,
        risk={"direction": "above", "orange": 8, "red": 16}),
    "scrape_delay_min": Tunable(
        "archive", "float", "Shortest random wait between two requests.",
        recommended=0.5, min=0.0, max=10.0, step=0.05, unit="s",
        risk={"direction": "below", "orange": 0.25, "red": 0.1}),
    "scrape_delay_max": Tunable(
        "archive", "float", "Longest random wait between two requests.",
        recommended=1.2, min=0.0, max=15.0, step=0.05, unit="s",
        risk={"direction": "below", "orange": 0.5, "red": 0.2}),
    "archive_request_timeout": Tunable(
        "archive", "int", "Timeout of a single archive.org request.",
        recommended=60, min=5, max=120, unit="s"),
    "archive_retry_count": Tunable(
        "archive", "int", "Retries after a failed request to the capture index.",
        recommended=3, min=0, max=3),
    "scrape_max_retries": Tunable(
        "archive", "int", "Retries on a failed page download.",
        recommended=3, min=0, max=10),
    "archive_hard_cooldown_base": Tunable(
        "archive", "int", "First pause after archive.org refuses connections.",
        recommended=120, min=10, max=3600, unit="s",
        risk={"direction": "below", "orange": 60, "red": 30}),
    "archive_hard_cooldown_max": Tunable(
        "archive", "int", "Longest pause after refusals; the pause grows with each one.",
        recommended=1800, min=60, max=7200, unit="s"),
    "archive_hard_streak_reset": Tunable(
        "archive", "int", "Time without refusal after which the pause is back to its first length.",
        recommended=900, min=60, max=7200, unit="s"),
    # --- Common Crawl ---------------------------------------------------------
    # A group of its own, the switch first: off, its default, none of the
    # lines after it does anything, and they were shown under archive.org with
    # the switch at the bottom of the page.
    # Read by each scan request and preflight: applies at once.
    "commoncrawl_enabled": Tunable(
        "commoncrawl", "bool", "Offer Common Crawl as a second archive a scan may read, alone or with the Wayback Machine. Off, nothing is ever asked of Common Crawl.",
        recommended=False),
    # The rest when commoncrawl_enabled is on (services/cc_politeness.py).
    # Read on every request: no hook needed. Its index is one small shared
    # server, hence the low red zones; it always takes one connection at most.
    "cc_index_rate_per_minute": Tunable(
        "commoncrawl", "int", "Common Crawl: starting request rate towards its index server.",
        recommended=20, min=1, max=60, unit="req/min",
        risk={"direction": "above", "orange": 30, "red": 60}),
    "cc_index_rate_max": Tunable(
        "commoncrawl", "int", "Common Crawl: ceiling of the index request rate.",
        recommended=30, min=1, max=60, unit="req/min",
        risk={"direction": "above", "orange": 30, "red": 60}),
    "cc_data_rate_per_minute": Tunable(
        "commoncrawl", "int", "Common Crawl: starting rate of record downloads.",
        recommended=60, min=1, max=600, unit="req/min",
        risk={"direction": "above", "orange": 120, "red": 300}),
    "cc_data_rate_max": Tunable(
        "commoncrawl", "int", "Common Crawl: ceiling of the record download rate.",
        recommended=120, min=1, max=600, unit="req/min",
        risk={"direction": "above", "orange": 120, "red": 300}),
    "cc_data_concurrency": Tunable(
        "commoncrawl", "int", "Common Crawl: simultaneous record downloads, all scans combined.",
        recommended=2, min=1, max=8,
        risk={"direction": "above", "orange": 3, "red": 5}),
    "cc_request_budget": Tunable(
        "commoncrawl", "int", "Common Crawl: requests one scan may send, index and records. 0 removes the bound.",
        recommended=400, min=0, max=10000, infinite_at=0,
        risk={"direction": "above", "orange": 1000, "red": 3000}),
    "cc_max_pages_per_scan": Tunable(
        "commoncrawl", "int", "Common Crawl: records downloaded per scan, chosen year by year.",
        recommended=300, min=1, max=5000,
        risk={"direction": "above", "orange": 1000, "red": 3000}),
    "cc_max_crawls": Tunable(
        "commoncrawl", "int", "Common Crawl: crawls read per scan, the newest of each year.",
        recommended=16, min=1, max=60,
        risk={"direction": "above", "orange": 24, "red": 48}),
    "cc_max_pages_per_crawl": Tunable(
        "commoncrawl", "int", "Common Crawl: index pages read per crawl (about 3000 captures each).",
        recommended=2, min=1, max=20,
        risk={"direction": "above", "orange": 4, "red": 10}),
    "cc_preflight_deadline_seconds": Tunable(
        "commoncrawl", "int", "Common Crawl: longest index reading for the scope page; the scan reads the rest.",
        recommended=45, min=5, max=120, unit="s"),
    "cc_index_deadline_seconds": Tunable(
        "commoncrawl", "int", "Common Crawl: longest index reading within a scan.",
        recommended=300, min=30, max=1800, unit="s"),
    # --- snapshot selection ------------------------------------------------
    "hosted_snapshot_ceiling": Tunable(
        "selection", "int", "Most captures a scan reads. 0 removes the cap and scans the domain in full.",
        recommended=3000, min=0, max=100000, infinite_at=0),
    # --- scans & queue -----------------------------------------------------
    "max_active_total": Tunable(
        "queue", "int", "Scans running at the same time; the rest wait in queue.",
        recommended=1, min=1, max=10,
        risk={"direction": "above", "orange": 2, "red": 4}),
    "max_queue_total": Tunable(
        "queue", "int", "Hard cap on running plus waiting scans.",
        recommended=100, min=1, max=1000),
    "scan_timeout_seconds": Tunable(
        "queue", "int", "Longest time a scan may run.",
        recommended=3600, min=60, max=86400, unit="s"),
    "scrape_budget_seconds": Tunable(
        "queue", "int", "Longest time for downloading; past it the scan analyses what it already has. 0 removes the limit.",
        recommended=0, min=0, max=86400, unit="s"),
    "scan_retention_days": Tunable(
        "queue", "int", "How long finished scans are kept and reused. 0 keeps them forever.",
        recommended=14, min=0, max=3650, unit="days", infinite_at=0),
    "page_cache_enabled": Tunable(
        "queue", "bool", "Keep the pages read from archive.org on this server's disk, so that scanning a domain again does not ask for them twice. They can hold secrets and personal data: each one is deleted with the last scan that read it.",
        recommended=False, hook="page_cache"),
    "page_cache_max_mb": Tunable(
        "queue", "int", "Most disk space the kept pages may take; past it the oldest are deleted.",
        recommended=500, min=PAGE_CACHE_MB_BOUNDS[0], max=PAGE_CACHE_MB_BOUNDS[1], unit="MB", hook="page_cache"),
    "scan_import_enabled": Tunable(
        "queue", "bool", "Accept scans from a WayTrace archive, a file written by this instance or another. Its findings cannot be verified: the report says it was imported.",
        recommended=True),
    "cleanup_interval_seconds": Tunable(
        "queue", "int", "Pause between expired-scan cleanup passes.",
        recommended=3600, min=60, max=86400, unit="s"),
    # --- advanced ----------------------------------------------------------
    # expose_api_docs, cors_origins and max_request_body_bytes are not here on
    # purpose: see the module docstring.
    # log_level reaches the log sinks through main._configure_logging(), which
    # the lifespan runs again once the overrides are loaded: a level saved
    # here applies at the next start.
    "log_level": Tunable(
        "advanced", "choice", "Verbosity of the server logs.",
        recommended="INFO", restart=True,
        choices=("DEBUG", "INFO", "WARNING", "ERROR")),
}

# Boot values, captured before any override lands: what "reset" returns to.
_boot_values: dict[str, object] = {}
_overrides: dict[str, object] = {}


def _ensure_boot_snapshot() -> None:
    if not _boot_values:
        for key in TUNABLES:
            _boot_values[key] = getattr(settings, key)


def boot_value(key: str):
    _ensure_boot_snapshot()
    return _boot_values[key]


def overrides() -> dict[str, object]:
    return dict(_overrides)


def coerce(key: str, value) -> object:
    """Validate `value` for `key` against the registry. Raises ValueError."""
    spec = TUNABLES.get(key)
    if spec is None:
        raise ValueError(f"unknown setting: {key}")
    if spec.type == "bool":
        if isinstance(value, bool):
            return value
        raise ValueError(f"{key}: expected a boolean")
    if spec.type in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key}: expected a number")
        # NaN passed every bound and was saved: the page then failed to load,
        # after a restart too. An infinite value, or an integer too large for
        # a float, failed with a 500.
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError(f"{key}: expected a finite number")
        out = int(value) if spec.type == "int" else float(value)
        if spec.type == "int" and float(value) != out:
            raise ValueError(f"{key}: expected an integer")
        if spec.min is not None and out < spec.min:
            raise ValueError(f"{key}: below technical minimum {spec.min}")
        if spec.max is not None and out > spec.max:
            raise ValueError(f"{key}: above technical maximum {spec.max}")
        return out
    if spec.type == "choice":
        if not isinstance(value, str) or value not in spec.choices:
            raise ValueError(f"{key}: must be one of {', '.join(spec.choices)}")
        return value
    if spec.type == "multichoice":
        if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
            raise ValueError(f"{key}: expected a list of strings")
        allowed = set(spec.choices)
        unknown = [v for v in value if v not in allowed]
        if unknown:
            raise ValueError(f"{key}: unknown value(s): {', '.join(unknown)}")
        # De-duplicate, preserving the canonical choices order for a stable blob.
        chosen = set(value)
        return [c for c in spec.choices if c in chosen]
    if spec.type == "str":
        if not isinstance(value, str):
            raise ValueError(f"{key}: expected a string")
        return value.strip()
    raise ValueError(f"{key}: unsupported type")


def _brought_back(key: str, value) -> object | None:
    """The nearest value the registry accepts for a number out of its bounds,
    None for anything else that is wrong with it."""
    spec = TUNABLES.get(key)
    if spec is None or spec.type not in ("int", "float") or isinstance(value, bool) \
            or not isinstance(value, (int, float)) or spec.min is None or spec.max is None:
        return None
    try:
        return coerce(key, type(value)(min(max(value, spec.min), spec.max)))
    except (ValueError, OverflowError):
        return None


def _say_brought_back(name: str, where: str, found, used) -> None:
    why = (f"WayTrace never sends archive.org more than {ARCHIVE_RATE_HARD_CAP} requests a minute"
           if used == ARCHIVE_RATE_HARD_CAP and name.lower().startswith("archive_rate_")
           else "that is as far as it goes")
    logger.warning("{} is {} {}: {} is used instead, {}", name, found, where, used, why)


def _run_hooks(hooks: set[str]) -> None:
    if "rate_reset" in hooks:
        from services import archive_rate
        # Not a rebuild: a pause in progress, the slow-down behind it and the
        # state of the bucket are archive.org's doing, not settings.
        archive_rate.reconfigure()
    if "sem_reset" in hooks:
        from services import scraper
        scraper.reset_global_semaphore()
    if "ua_reset" in hooks:
        from services import identity
        identity.reset_ua_cache()
    if "page_cache" in hooks:
        from services import page_cache
        page_cache.setting_changed()


def apply(values: dict[str, object]) -> list[str]:
    """setattr validated values onto settings, run re-init hooks.

    Returns the keys that still need a restart to take effect.
    """
    _ensure_boot_snapshot()
    hooks: set[str] = set()
    restart: list[str] = []
    for key, value in values.items():
        setattr(settings, key, value)
        spec = TUNABLES[key]
        if spec.hook:
            hooks.add(spec.hook)
        if spec.restart:
            restart.append(key)
    _run_hooks(hooks)
    return restart


async def save_overrides(values: dict[str, object]) -> None:
    from db import set_app_state
    _ensure_boot_snapshot()
    for key, value in values.items():
        # A value equal to the one the server started with changes nothing,
        # and saved it went on winning over .env once .env changed: the
        # first-run wizard sends its fields even left empty.
        if value == _boot_values.get(key):
            _overrides.pop(key, None)
        else:
            _overrides[key] = value
    await set_app_state(_STATE_KEY, json.dumps(_overrides))


async def reset_keys(keys: list[str] | None) -> None:
    """Drop overrides (all when keys is falsy) and restore boot values."""
    from db import set_app_state
    _ensure_boot_snapshot()
    targets = list(_overrides) if not keys else [k for k in keys if k in TUNABLES]
    restore = {}
    for key in targets:
        _overrides.pop(key, None)
        restore[key] = _boot_values[key]
    if restore:
        apply(restore)
    await set_app_state(_STATE_KEY, json.dumps(_overrides))


async def load_overrides() -> None:
    """Boot: snapshot defaults, then re-apply persisted overrides."""
    from db import get_app_state, set_app_state
    _ensure_boot_snapshot()
    for key, (found, used) in adjusted_settings.items():
        _say_brought_back(key.upper(), "in .env or the environment", found, used)
    raw = await get_app_state(_STATE_KEY)
    if not raw:
        return
    try:
        stored = json.loads(raw)
    except ValueError:
        logger.warning("cfg_overrides: unreadable JSON, ignoring")
        return
    valid: dict[str, object] = {}
    changed = False
    for key, value in stored.items():
        if key not in TUNABLES:
            # A setting of another version: forgotten, not complained about at
            # every start.
            logger.info("cfg_overrides: {} is no longer a setting, forgotten", key)
            changed = True
            continue
        try:
            valid[key] = coerce(key, value)
        except ValueError as exc:
            used = _brought_back(key, value)
            if used is None:
                logger.warning(f"cfg_overrides: dropping {key}: {exc}")
                continue
            valid[key] = used
            changed = True
            _say_brought_back(key, "on the Settings page", value, used)
    _overrides.clear()
    _overrides.update(valid)
    if changed:
        # Written down, so the page and the next start agree with it.
        await set_app_state(_STATE_KEY, json.dumps(_overrides))
    if valid:
        apply(valid)
        logger.info(f"config overrides applied: {', '.join(sorted(valid))}")


def reset_state_for_tests() -> None:
    _overrides.clear()
    _boot_values.clear()

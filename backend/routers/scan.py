from __future__ import annotations

import asyncio
import copy
import html as html_text
import json
import re
from contextlib import asynccontextmanager
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from loguru import logger

from config import settings
from db import save_job as _save_job_to_db
from db import FTS_MAX_CHARS_PER_PAGE, FTS_MAX_PAGES, index_scan_pages, save_scan_favicons, save_scan_urls
from models import (
    DateRange,
    JobCreate,
    JobStatus,
    PathGroup,
    PreflightResponse,
    ScanConfig,
    ScanCreateResponse,
    SnapshotDetail,
    SubdomainGroup,
    snapshot_url_problem,
)
from services.cdx import CDX_DILUTION_FACTOR, CdxRefused, cached_index, fetch_cdx_snapshots
from services.cdx import cached_inventory, seconds_before_asking_again
from services import archive_events, archive_health, archive_lock, archive_rate, known_captures, url_inventory
from services import background_tasks
from services import same_content as by_content
from services import sources as scan_sources
from services import page_history, page_lines, site_files, strata
from services import value_index
from services.extractor.version import EXTRACTOR
from services.scan_scope import categories_searched
from services.extractor import (
    ALL_CATEGORIES, compute_highlights,
    new_accum, mine_subdomains, process_page, finalize_accum,
    summarize_extraction_limits,
)
from services.extractor import guards
from services.extractor.favicon_extract import is_image
from services.extractor.kept import left_out
from services.extractor.assigned_secrets_extract import mask_secrets
from services.extractor.page_secrets import hide_secrets, without
from services.extractor.url_credentials_extract import mask_url_passwords
from services.extractor.captures import (
    capture_table, forget_captures, identical_captures, last_read, pack_table, same_captures,
)
from services.extractor.finalize import ALL_CATEGORIES, live_counts as counts_so_far, merge_analytics_ids
from services.favicon_hash import hash_favicons, keeping as keeping_favicons, numbered_icons
from services.filters import (
    filter_snapshots, _compute_cap, _normalize_path, _score_path, _evenly_spaced,
    _allocate_budget_by_year,
)
from services.ip_utils import get_client_ip
from services.scraper import scrape_snapshots
from store import store, job_ref, PerIpLimitError, QueueFullError

router = APIRouter(prefix="/api", tags=["scan"])


def _searchable_text(html: str | None, met: set[str] | None = None) -> str:
    """The text of a page as the page index keeps it: visible, line by line,
    its passwords masked, cut to size.

    Every finding masks the passwords it quotes, and the page index gave them
    back in the results of a search. The secrets are looked for in the page
    itself, where their name and their value still have their tags between
    them ("DB_PASSWORD" in one cell, its value in the next), then in the text.
    Those found are added to ``met``, for _hide_from_every_page."""
    if not html:
        return ""
    page = guards.regex_text(html)
    masked, secrets = hide_secrets(page, met if met is not None and len(met) < _MAX_SECRETS_MET else None)
    lines = page_lines.with_breaks(masked + html[len(page):])
    if not lines:
        return ""
    text = without(lines.replace(page_lines.BREAK, " "), secrets)
    return page_lines.put_back(mask_secrets(mask_url_passwords(text)), lines)[:FTS_MAX_CHARS_PER_PAGE]


def _searchable_file(text: str | None, kind: str, met: set[str]) -> str:
    """What the page index keeps of a file of the site: a robots.txt, line by
    line. Not a script nor a sitemap: a line of minified code is a whole file,
    and a list of addresses is in the report."""
    if kind != site_files.ROBOTS or not text:
        return ""
    lines = guards.regex_text(text)[:FTS_MAX_CHARS_PER_PAGE * 2].splitlines()
    return _searchable_text("<br>".join(map(html_text.escape, lines)), met)


# A short one, or one without a digit nor a capital in it, can be a word of the
# other pages, the name of the site to begin with.
_TELLING_SECRET = re.compile(r"(?=.*(?:\d|[a-z][A-Z])).{8}", re.S)
# Secrets looked for in every page of a scan, the longest first; and those
# gathered to choose them from, since a hostile page can give any number.
_MAX_SECRETS_EVERYWHERE, _MAX_SECRETS_MET = 200, 5_000


def _hide_from_every_page(rows: list[tuple[str, str, str]], met: set[str]) -> list[tuple[str, str, str]]:
    """The (timestamp, url, text) of the page index, without the secrets any
    of the pages gave next to their name. A capture that no longer says
    "Password:" before one would show it, beside the capture that masks it."""
    secrets = sorted(filter(_TELLING_SECRET.match, met), key=lambda s: (-len(s), s))[:_MAX_SECRETS_EVERYWHERE]
    return [(timestamp, url, without(text, secrets)) for timestamp, url, text in rows] if secrets else rows


# ---------------------------------------------------------------------------
# SSE frame formatting
# ---------------------------------------------------------------------------

SSE_EVENT_TYPES: tuple[str, ...] = (
    "progress", "complete", "error", "expired",
    "phase", "source_started", "source_completed", "source_failed", "source_skipped",
)


def format_sse_event(event_id: int, event_type: str, data: dict) -> str:
    """Format a single SSE frame.

    Returns the full ``id:..\\nevent:..\\ndata:..\\n\\n`` block. Unknown
    event types are not rejected (the SSE protocol passes them through),
    but a debug log is emitted so future regressions surface in dev.
    """
    if event_type not in SSE_EVENT_TYPES:
        logger.debug("SSE: unknown event type {!r}", event_type)
    return f"id: {event_id}\nevent: {event_type}\ndata: {json.dumps(data)}\n\n"


# ---------------------------------------------------------------------------
# Scan pipeline (CDX -> filter -> scrape, with extraction overlapping the scrape)
# ---------------------------------------------------------------------------

# Failure taxonomy. A failed scan used to carry an empty meta, so "why did
# these scans fail" could only be answered from container logs that a rebuild
# destroys. The cause is now part of the record.
#
# The codes are deliberately coarse and stable: they name what the operator can
# act on, not the exception class. `detail` keeps the raw text, bounded, for the
# cases the taxonomy has not met yet.
_FAILURE_SIGNATURES: tuple[tuple[str, str, str], ...] = (
    # (code, substring to look for, message shown to the person who ran the scan)
    #
    # Order matters: the timeout signature is checked before the generic
    # unreachable one, because the RuntimeError text carries both.
    ("archive_paused", "rate-limiting us",
     "Scanning is paused so this server does not get blocked by archive.org. "
     "Try again in a few minutes."),
    ("archive_paused", "cooling down",
     "Scanning is paused so this server does not get blocked by archive.org. "
     "Try again in a few minutes."),
    # A refused connection on the index (cdx.CdxBlocked): the pages stop at
    # it, and so does the scan.
    ("archive_paused", "refused the connection",
     "Scanning is paused so this server does not get blocked by archive.org. "
     "Try again in a few minutes."),
    # Not archive.org's doing: the root certificates of this machine, or an
    # interception on its network.
    ("tls_untrusted", "certificate not trusted",
     "This machine does not trust the certificate it received for archive.org, "
     "so the connection was not opened. Either its root certificates are missing "
     "(set SSL_CERT_FILE), or something on the network intercepts the connection."),
    # Not archive.org's doing either: this machine's DNS or network
    # (cdx.CdxUnreachable). Said of the machine WayTrace runs on, which on a
    # hosted instance is not the reader's.
    ("network_unreachable", "not reached from this machine",
     "archive.org could not be reached: its name was not resolved, or there is no "
     "network. Check the network connection and the DNS of the machine WayTrace "
     "runs on."),
    # A 403 on the index: the Wayback Machine does not serve this domain.
    ("cdx_refused", "refuses the capture index",
     "Archive.org refuses access to the archives of this domain. Trying again "
     "will not change that."),
    ("cdx_malformed", "malformed json",
     "Archive.org returned a snapshot index for this domain that we could not "
     "read."),
    # We stopped waiting. Not a size problem: measured 2026-09-06, the same
    # query took 8.7 s on one domain and over 50 s on a smaller one, and the
    # speed of that index varies through the day. Saying "archive.org is slow"
    # here would blame a third party for our own deadline.
    ("cdx_timeout", "timeouterror",
     "Archive.org's snapshot index for this domain did not answer within the "
     "time we allow. This is not about the size of the site, that index varies "
     "in speed from one hour to the next. Try again a little later."),
    # Archive.org answered, with an error. Here it really is their side.
    ("cdx_error", "cdx api unreachable",
     "Archive.org refused the snapshot index request. That is temporary on "
     "their side, try again in a few minutes."),
)


# A scan that reads Common Crawl alone fails when its index cannot be read at
# all. Kept out of _FAILURE_SIGNATURES, which matches exception texts and whose
# codes the interface translates one by one: until it knows these, it shows
# its sentence for an unidentified failure.
_CC_FAILURES = {
    "commoncrawl_paused":
        "Common Crawl asked this server to slow down, and its requests are paused "
        "for a few minutes. Archive.org scans are not affected. Try again later.",
    "commoncrawl_blocked":
        "Common Crawl is refusing connections from this server, so its requests "
        "are paused for a while. Archive.org scans are not affected.",
    "commoncrawl_disabled":
        "Common Crawl is not enabled on this instance.",
    "commoncrawl_unreachable":
        "Common Crawl's index could not be read: it answered with an error, or not "
        "within the time we allow. Try again later.",
}
_CC_FAILURE_CODES = {"commoncrawl_paused": "commoncrawl_paused", "blocked": "commoncrawl_blocked",
                     "commoncrawl_disabled": "commoncrawl_disabled"}


def classify_failure(exc: BaseException) -> tuple[str, str]:
    """Map an exception to (code, user-facing message).

    The codes name what the person can act on. `cdx_timeout` and `cdx_error`
    used to share one code, `cdx_unreachable`, which forced a single sentence
    onto two opposite situations: a deadline we set ourselves, and an error
    archive.org returned. Only the second is archive.org's fault, and the
    product should not attribute the first to them.
    """
    if isinstance(exc, asyncio.TimeoutError):
        return "scan_timeout", (
            f"The scan passed {settings.scan_timeout_seconds // 60} minutes and was "
            "stopped."
        )
    from services.cc_politeness import CcError
    if isinstance(exc, CcError):
        # Common Crawl's failures have codes of their own: none of them is
        # archive.org's doing, and the sentences above all name it.
        code = _CC_FAILURE_CODES.get(exc.code, "commoncrawl_unreachable")
        return code, _CC_FAILURES[code]
    text = str(exc).lower()
    for code, needle, message in _FAILURE_SIGNATURES:
        if needle in text:
            return code, message
    return "unexpected", (
        "The scan failed for a reason we have not identified yet. The details "
        "are recorded on our side."
    )


def _failure_meta(domain: str, code: str, exc: BaseException, start: float) -> dict:
    """Minimal, durable record of why a scan failed. No results, no page data:
    just enough to answer 'why did this fail' months later without logs."""
    return {
        "domain": domain,
        "error": code,
        # Bounded and type-prefixed: a RuntimeError with an empty str() is
        # exactly what made the CDX timeouts unreadable in the logs.
        "error_detail": f"{type(exc).__name__}: {exc}"[:300],
        "failed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scan_duration_seconds": round(time.time() - start, 1),
    }


class _ScanProbe:
    """What a scan cost archive.org and where its time went.

    The one thing this project must never do is get its address blocked, and
    after a block the questions are always the same: how many requests had
    left, at what rate, what archive.org had answered before it stopped
    answering, and how long each part of the scan took. None of it was
    recorded: the request count went into a log line of the scraper, the
    incidents into a table, the rest nowhere.

    The requests and the incidents are the scan's own: run_scan has them
    counted into `tally` (archive_events.count_for). The governor's cuts and
    pauses hold every request of the process, so those are the difference
    between two readings of its counters, whatever else ran meanwhile.
    """

    def __init__(self) -> None:
        self._before = archive_events.totals()
        self.tally = archive_events.new_tally()
        self.phases: dict[str, float] = {}

    def phase(self, name: str, seconds: float) -> None:
        self.phases[name] = round(self.phases.get(name, 0.0) + max(0.0, seconds), 1)

    def timings(self) -> dict:
        return dict(self.phases)

    def archive(self, scrape_stats: dict | None = None) -> dict:
        seen = archive_events.since(self._before)
        own = {family: {key: n for key, n in sorted(self.tally[family].items()) if n > 0}
               for family in ("requests", "incidents")}
        requests = own["requests"]
        if scrape_stats and scrape_stats.get("requests") is not None:
            # The pages: counted by the scraper itself, redirect hops and
            # retries included.
            requests["replay"] = scrape_stats["requests"]
        download = self.phases.get("download_seconds") or 0.0
        pages = requests.get("replay") or 0
        return {
            "requests": requests,
            "incidents": own["incidents"],
            "refusals": seen["refusals"],
            "pauses": seen["pauses"],
            "paused_seconds": seen["paused_seconds"],
            # Requests per minute over the download, pauses included: what
            # archive.org saw, to set against the ceiling.
            "rate_avg_per_minute": round(pages / download * 60.0, 1) if download >= 1 else None,
            "rate_end_per_minute": archive_rate.current_rate_per_minute(),
        }


# The probe of each scan in progress, by job id. Not an argument of
# _scan_pipeline: that function is called through run_scan only, and replaced
# in tests by doubles that take the five arguments it has always had.
_probes: dict[str, _ScanProbe] = {}


def _log_scan_summary(job_id: str, status: str, probe: _ScanProbe, live: dict | None) -> None:
    """One line per finished scan, whatever its outcome, and the same figures
    kept for /api/diagnostics. No domain and no id: see store.job_ref."""
    meta = (live or {}).get("meta") or {}
    archive = meta.get("archive") or probe.archive()
    timings = meta.get("timings") or probe.timings()
    summary = {
        "job": job_ref(job_id),
        "status": status,
        "error": meta.get("error"),
        "ended_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pages_selected": meta.get("snapshots_analyzed"),
        "pages_scraped": meta.get("pages_scraped"),
        "pages_failed": meta.get("pages_failed"),
        **({"pages_from_cache": meta["pages_from_cache"]} if "pages_from_cache" in meta else {}),
        "connections_opened": meta.get("connections_opened"),
        "duration_seconds": meta.get("scan_duration_seconds"),
        "archive": archive,
        "timings": timings,
    }
    archive_events.remember_scan(summary)

    def _pairs(values: dict) -> str:
        return " ".join(f"{k}={v}" for k, v in values.items()) or "none"
    logger.info(
        "Scan summary for job {}: status={}{} pages={}/{}{} failed={} | archive.org: requests [{}] "
        "connections={} incidents [{}] rate cuts={} pauses={} ({}s) rate avg={}/min end={}/min | "
        "time [{}] total={}s",
        summary["job"], status, f" ({summary['error']})" if summary["error"] else "",
        summary["pages_scraped"], summary["pages_selected"],
        f" from_cache={summary['pages_from_cache']}" if "pages_from_cache" in summary else "",
        summary["pages_failed"],
        _pairs(archive["requests"]), summary["connections_opened"], _pairs(archive["incidents"]),
        archive["refusals"], archive["pauses"], archive["paused_seconds"],
        archive["rate_avg_per_minute"], archive["rate_end_per_minute"],
        _pairs(timings), summary["duration_seconds"],
    )


@asynccontextmanager
async def _archive_turn_for_scan(job_id: str):
    """This machine's turn to talk to archive.org, for one scan.

    A command-line scan in another process runs its own governor; the two
    would add their rates up. The scan waits for that process to be done
    (scans of this server share one turn, they already share one governor).
    The wait is not counted in the scan's time limit: run_scan starts the
    scan's clock once the turn is held. Yields whether it was waited for."""
    try:
        async with archive_lock.archive_turn(wait_seconds=0):
            yield False
            return
    except archive_lock.ArchiveBusy:
        pass
    logger.info("Job {} waits for another WayTrace process to finish with archive.org", job_ref(job_id))
    async with archive_lock.archive_turn():
        yield True


async def run_scan(
    job_id: str,
    config: ScanConfig | None = None,
    selected_snapshots: list[dict] | None = None,
) -> None:
    """Main scan pipeline with timeout protection.

    When called by the queue worker (no positional args beyond job_id), config and
    selected_snapshots are pulled from the job state set at submission time.
    """
    job = await store.get_job(job_id)
    if job is None:
        return
    # The user may have cancelled/deleted this scan in the window between the
    # queue worker promoting it and this task starting. Honour that: don't flip
    # cancelled -> running (which would run the scan anyway and, worse, let
    # _persist_and_finish re-insert the row delete_scan just hard-deleted).
    if job.get("status") == "cancelled":
        logger.info("Job {} was cancelled before start; skipping", job_ref(job_id))
        await _drop_cancelled_row(job_id, job)
        await store.finish_job(job_id)
        return
    if config is None:
        config = job.get("config")
    if selected_snapshots is None:
        selected_snapshots = job.get("selected_snapshots")

    domain = job["domain"]
    start = time.time()
    # When the scan got its turn with archive.org: its time limit, and every
    # deadline inside it, count from there (see below).
    begun = start
    # From here on cancel_job may cancel this task, so the try/finally that
    # frees the slot must begin with no await in between.
    if not await store.mark_running(job_id, asyncio.current_task()):
        logger.info("Job {} was cancelled before start; skipping", job_ref(job_id))
        await _drop_cancelled_row(job_id, job)
        await store.finish_job(job_id)
        return
    probe = _probes[job_id] = _ScanProbe()
    counting = archive_events.count_for(probe.tally)
    created = job.get("created_at")
    if isinstance(created, datetime):
        probe.phase("queued_seconds", (datetime.now(timezone.utc) - created).total_seconds())
    try:
        # Mirror the transition to the persisted row (restart-proof queue): a
        # restart re-enqueues 'running' rows from zero. Best-effort only.
        try:
            from db import update_job_queue_status
            await update_job_queue_status(job["url_id"], "running")
        except Exception:
            pass
        logger.info("Scan started for job {}", job_ref(job_id))

        async with _archive_turn_for_scan(job_id) as waited:
            # The turn may have been waited for, behind a command-line scan
            # of this machine: up to its own time limit, an hour. The
            # deadlines of the download, of the extraction and of the
            # favicons were counted from before that wait, so a scan that
            # waited long enough read the index, asked for no page, and was
            # saved complete and empty, then handed back for 14 days.
            begun = time.time()
            if waited:
                probe.phase("turn_wait_seconds", begun - start)
            await asyncio.wait_for(
                _scan_pipeline(job_id, domain, begun, config, selected_snapshots),
                timeout=settings.scan_timeout_seconds,
            )
    except asyncio.TimeoutError as exc:
        logger.warning("Job {} timed out after {}s", job_ref(job_id), settings.scan_timeout_seconds)
        code, message = classify_failure(exc)
        await store.update_job(
            job_id, status="failed", step=message,
            meta=_failure_meta(domain, code, exc, begun),
        )
    except Exception as exc:
        code, message = classify_failure(exc)
        # A CDX budget exhaustion on a mega-domain is an expected outcome, not a
        # defect: log it at warning without the traceback so real bugs stay
        # visible in the log stream.
        if code == "unexpected":
            logger.exception("Scan failed for job {}: {!r}", job_ref(job_id), exc)
        else:
            logger.warning("Scan failed for job {} ({}): {}", job_ref(job_id), code, exc)
        await store.update_job(
            job_id, status="failed", step=message,
            meta=_failure_meta(domain, code, exc, begun),
        )
    finally:
        _probes.pop(job_id, None)
        try:
            ended = await store.get_job(job_id)
            _log_scan_summary(job_id, (ended or {}).get("status") or "gone", probe, ended)
        except Exception as exc:      # a summary must never cost the save below
            logger.debug("scan summary skipped: {}", exc)
        archive_events.stop_counting(counting)
        await _persist_and_finish(job_id, start)


async def _drop_cancelled_row(job_id: str, job: dict) -> None:
    """The queued row of a job cancelled before it started. Freeing its slot
    alone left the row, and the next start of the server restored it and ran
    the whole scan that had been cancelled (store.restore_pending_jobs).
    delete_scan removes it itself; a command-line scan relies on this."""
    try:
        from db import delete_job as _delete_job
        await _delete_job(job["url_id"])
    except Exception:
        logger.exception("Could not drop cancelled job row {}", job_ref(job_id))


# Seconds waited before each try at saving a finished scan (the first is
# immediate). Each try already waits five seconds for a locked database.
_SAVE_RETRY_PAUSES = (0, 3, 10)


async def _persist_and_finish(job_id: str, start: float) -> None:
    """Persist the final job state to the jobs table and free the queue slot."""
    live = await store.get_job(job_id)
    if live is None:
        return
    if live.get("status") == "cancelled":
        # The user deleted this scan while it was still running. Persisting it
        # now would re-insert the row that delete_scan just hard-deleted (and
        # revive it with a fresh expiry). Also drop the queued row written at
        # submission time (restart-proof queue), so a cancelled scan can never
        # be resurrected by the startup restore. Free the slot and stop.
        try:
            from db import delete_job as _delete_job
            await _delete_job(live["url_id"])
        except Exception:
            logger.exception("Could not drop cancelled job row {}", job_ref(job_id))
        # Stopped part way: its duration is not that of a scan.
        await store.finish_job(job_id)
        return
    now = datetime.now(timezone.utc)
    from store import retention_timedelta
    retention = retention_timedelta()   # 0 retention days = keep forever
    # The example-domain scan is the permanent product demo: it must survive
    # the retention purge so the homepage "See an example" button always has
    # a report to open. Effectively never expires.
    if (
        settings.example_scan_domain
        and live["domain"] == settings.example_scan_domain
        and live.get("status") == "completed"
    ):
        retention = timedelta(days=365 * 100)
    # Tried again, after a pause, when it fails: a database that stayed locked
    # past its timeout, most of the time. One failed write used to be the end
    # of it: the results of a scan that had just sent its thousands of
    # requests were dropped from memory, and the row left "running" had the
    # whole scan run again at the next start.
    # The archive read, for the reuse guardrail. A Wayback scan leaves the
    # column as every scan before it did (NULL, read as "wayback").
    source = scan_sources.scan_source(live.get("config"))
    source_kw = {"source": source} if source != scan_sources.WAYBACK else {}
    captures_kw = {}
    if live.get("pages") is not None:
        captures_kw["captures"] = await asyncio.to_thread(pack_table, live["pages"])
    for pause in _SAVE_RETRY_PAUSES:
        if pause:
            await asyncio.sleep(pause)
        if live.get("deleted"):
            break
        try:
            await _save_job_to_db(
                url_id=live["url_id"],
                domain=live["domain"],
                client_ip=live.get("client_ip", "0.0.0.0"),
                created_at=live["created_at"],
                expires_at=now + retention,
                completed_at=now if live.get("status") in ("completed", "failed") else None,
                status=live.get("status", "failed"),
                meta=live.get("meta"),
                results=live.get("results"),
                **source_kw, **captures_kw,
            )
            # What it has in common with the other scans, for their reports
            # and this one (services/value_index.py). Never costs the save.
            if live.get("status") == "completed":
                await value_index.index_scan(live["url_id"], live.get("results"), live.get("meta"))
            break
        except Exception:
            logger.exception("Failed to persist job {} to DB", job_ref(job_id))
    if live.get("deleted"):
        # Deleted once it was over, when there is nothing left to cancel, and
        # before or while a try above wrote it: the row must not come back.
        await _drop_cancelled_row(job_id, live)
        await store.finish_job(job_id)
        return

    # A scan whose pages came from this server's disk says nothing of how long
    # the next one takes, nor does one that failed or asked for no page: they
    # are left out of the average the queue announces.
    meta = live.get("meta") or {}
    timed = (live.get("status") == "completed" and not meta.get("pages_from_cache")
             and meta.get("pages_attempted"))
    duration = time.time() - start if timed else None
    await store.finish_job(job_id, duration_seconds=duration)


def _file_captures(pages: list[dict], twins: list[tuple[str, str, str, str]]) -> int:
    """How many captures of the table are files of the site: those read, and
    those that count as read for having the content of one (same_captures)."""
    read = {(p["timestamp"], p["url"]) for p in pages if p.get("file") and not p.get("unextracted")}
    return len(read) + sum(1 for _url, _ts, url, ts in twins if (ts, url) in read)


def resolve_categories(config: ScanConfig | None) -> list[str] | None:
    """Which extraction categories a scan runs. A non-empty explicit per-scan
    list wins; otherwise fall back to the instance default
    (`settings.default_categories`); if that is also empty, return None meaning
    "run all categories". An explicit empty list is normalised to None (all),
    never "extract nothing", so no code path can produce an all-empty report."""
    if config is not None and config.categories:
        return config.categories
    if settings.default_categories:
        return list(settings.default_categories)
    return None


# What the scan keeps for itself after the download: draining the extraction
# queue, finalize, highlights, the page index, the save. Measured well under a
# minute for 3000 pages; five minutes leaves room on a loaded machine.
# That measure dates from when one network segment of each page was kept. With
# whole pages the extraction costs 5 to 8 ms per KB and can lag behind the
# download, so the backlog is bounded (_MAX_PENDING_HTML_CHARS) and what is
# still not extracted when _FINALIZE_RESERVE_SECONDS are left is let go.
_POST_SCRAPE_RESERVE_SECONDS = 300
# The end of the scan, kept free of extraction: finalize, favicons, highlights,
# the page index. A scan that ran past its timeout in this phase was cancelled
# and saved as failed with nothing, after downloading everything.
_FINALIZE_RESERVE_SECONDS = 60
# HTML downloaded and not yet extracted, in characters, past which the scraper
# is not given the go-ahead for another request. The queue was unbounded: a
# slow extraction let every page pile up in memory, 10 MB a page at worst.
# Eight million characters are about a minute of extraction on one core, and
# what the reserve above can absorb on a machine three times slower.
_MAX_PENDING_HTML_CHARS = 8_000_000
# A batch goes to the extraction thread at 25 pages or at this much HTML,
# whichever comes first: a batch of large pages used to run for minutes with
# no count published and no way to stop it. Must stay under the bound above,
# or a full backlog could sit in a batch that never starts.
_BATCH_MAX_HTML_CHARS = 2_000_000
# Nor does a batch wait longer than this for its other pages, once one more
# arrives: at 75 requests a minute, twenty-five pages are twenty seconds
# during which the page of the scan has nothing new to show. The same pages
# are read, in smaller batches; no request depends on it.
_BATCH_MAX_WAIT_SECONDS = 5.0
# Extraction pace assumed until one has been measured, on the slow side.
_ASSUMED_SECONDS_PER_CHAR = 20e-6
# A page still being extracted after this long is left behind: its budget is 15
# seconds at most (services/extractor/guards.py), so what holds it is something
# that budget cannot interrupt. The thread cannot be stopped either, and goes
# on beside the scan: past _MAX_PAGES_LEFT_BEHIND the scan extracts no more.
_PAGE_STALL_SECONDS = 120.0
_MAX_PAGES_LEFT_BEHIND = 3
# How often a page being extracted is looked at.
_STALL_POLL_SECONDS = 1.0
# What a scan stopped at its time limit during the extraction has to finalize
# and save what it extracted, on top of that limit.
_OVERTIME_SECONDS = 120.0
# Favicon hashing is best effort: at most this long, and never into the last
# seconds of the scan, which the highlights, the page index and the save need.
_FAVICON_MAX_SECONDS = 120.0
_AFTER_FAVICONS_RESERVE_SECONDS = 30.0


# A pause archive.org asked for that a scan sits through before it reads the
# index. While a longer one runs, the queue waits, a new scan with it.
_SCAN_WAITS_OUT_SECONDS = 120.0

# A scan asked for while archive.org is left alone is kept in the queue, and
# the worker starts it once the pause is over, as the scans waiting already
# (services/background_tasks.py). False: it is refused with a 503
# archive_paused instead, as before, and the scope page counts the pause down
# and asks again by itself while it stays open.
_PAUSED_SCANS_WAIT_IN_QUEUE = True


def _scrape_deadline(start: float) -> float:
    """time.monotonic() instant at which the download must stop so the scan
    ends inside scan_timeout_seconds with what it fetched. Without it a scan
    still downloading at the timeout was killed by wait_for and saved as
    failed with no results at all; SCRAPE_BUDGET_SECONDS, which avoids that,
    defaults to off. Counted from the scan start (time.time()), since the
    CDX phase has already spent part of the time."""
    timeout = settings.scan_timeout_seconds
    reserve = min(_POST_SCRAPE_RESERVE_SECONDS, timeout * 0.2)
    left = start + timeout - reserve - time.time()
    return time.monotonic() + left


def _extract_deadline(start: float) -> float:
    """time.monotonic() instant past which pages are no longer extracted, so
    that the scan finalizes and saves inside scan_timeout_seconds. The pages
    left are counted and the report says it is partial (extract_budget)."""
    timeout = settings.scan_timeout_seconds
    reserve = min(_FINALIZE_RESERVE_SECONDS, timeout * 0.05)
    left = start + timeout - reserve - time.time()
    return time.monotonic() + left


def _index_retries(most: int) -> int:
    """Retries of one index query: ARCHIVE_RETRY_COUNT, and never more than
    `most`, which is what the query's deadline has room for.

    The setting lowers the count (0 asks once and gives up) and cannot raise
    it: a higher value sends exactly what the defaults send."""
    return max(0, min(most, settings.archive_retry_count))


# What one look at the capture index may take. The index answers in a few
# seconds or in more than a minute from one hour to the next, and a request
# used to be cut at 45 s: the slowest answers were thrown away just before
# they came. The whole stays under the 120 s after which a reverse proxy
# commonly gives up.
_INDEX_DEADLINE_SECONDS = 105
_INDEX_REQUEST_SECONDS = 90


async def _fetch_index(domain: str) -> dict:
    """The capture index for a domain, as the preflight and the scan read it.

    One query, asked again when archive.org turns it away. Its front door holds
    a request for five seconds, then answers 503 "Temporarily Offline" when it
    has no room, whatever the question: the same query answers in full a few
    seconds later. So a 503 is worth a new try, and a slow answer is worth
    waiting for. Four requests at most, 5, 10 and 20 s apart, and never with
    less than half its time left (cdx._MIN_ATTEMPT_SHARE).

    collapse=timestamp:6 keeps path diversity (one capture per URL+month) and
    server_limit bounds what archive.org reads. Asking for less does not make
    it faster: on the same evening 5 000 rows took 43 s and 37 500 took 12 s.
    There used to be a second query (collapse=urlkey) after this one, given
    30 s: it seldom answered when the first had not, for up to two more
    requests.

    The failure is then remembered for a minute or two, so asking again at
    once sends nothing (cdx._UNANSWERED_SECONDS).
    """
    try:
        # use_cache: a recent CDX result (preflight or scan, < 6h) is reused
        # instead of re-querying archive.org. Big lever against throttling on
        # repeat lookups; the TTL keeps it fresh enough for a preview.
        return await fetch_cdx_snapshots(
            domain, max_snapshots=15_000,
            server_limit=int(15_000 * CDX_DILUTION_FACTOR),
            deadline_seconds=_INDEX_DEADLINE_SECONDS,
            request_timeout=_INDEX_REQUEST_SECONDS, retries=_index_retries(3),
            collapse="timestamp:6", use_cache=True,
        )
    except CdxRefused:
        raise
    except RuntimeError:
        # No answer, or archive.org cannot be asked right now. An index read
        # earlier for this domain is still exact, it only lacks the latest
        # captures: better than nothing, and it costs no request. Marked
        # `stale` when past its six hours.
        held = await cached_index(domain)
        if held is None:
            raise
        logger.info("Index of {} served from an earlier answer ({}s old)",
                    domain, int(time.time() - (held.get("cached_at") or 0)))
        return held


def _inventory_cap() -> int:
    try:
        return max(0, int(settings.url_inventory_max or 0))
    except (TypeError, ValueError):
        return 0


async def _inventory_of_index(domain: str, cdx_result: dict) -> tuple[bytes | None, str | None, int | None]:
    """The URL inventory of the index this scan read: (compressed inventory,
    why there is none, its age in seconds). Never a request.

    Read live, the index answer carries it. Served from the cache, it is the
    file kept beside it, and an index cached before inventories existed has
    none ("old_index"). An answer that is neither (one from a stand-in for
    archive.org, such as the offline capture tool) is all the index the scan
    has, and the inventory is built from its rows."""
    if _inventory_cap() <= 0:
        return None, "disabled", None
    packed = cdx_result.get("urls_packed")
    if packed:
        return packed, None, _index_age(cdx_result)
    if cdx_result.get("cached_at"):
        held = await cached_inventory(domain, cdx_result.get("collapse", "timestamp:6"))
        if held is not None:
            return held[0], None, int(held[1])
        return None, "old_index", None
    try:
        packed = await asyncio.to_thread(
            url_inventory.build_packed, domain, cdx_result.get("snapshots") or [], _inventory_cap())
        return packed, None, None
    except Exception as exc:
        logger.warning("URL inventory not built: {!r}", exc)
        return None, "error", None


async def _inventory_of_selection(domain: str) -> tuple[bytes | None, str | None, int | None]:
    """The URL inventory for a scan handed its captures: the one kept beside
    the index the scope page read, from this server's cache. Nothing is asked
    of archive.org to get one ("no_index" when there is none)."""
    if _inventory_cap() <= 0:
        return None, "disabled", None
    held = await cached_inventory(domain)
    if held is None:
        return None, "no_index", None
    return held[0], None, int(held[1])


async def _keep_inventory(job_id: str, packed: bytes | None, missing: str | None,
                          age: int | None, pages: list[dict], identical=(), same=()) -> dict:
    """Store the scan's URL inventory, with what the scan did with each
    address and what a comparison of the texts of its captures has to know of
    them (page_history.notes_of), and return what its meta says about it
    (meta.urls). Best effort: an inventory that cannot be kept never costs the
    scan."""
    if packed is None:
        return {"available": False, "reason": missing or "no_index"}
    try:
        live = await store.get_job(job_id)
        url_id = live.get("url_id") if live else None
        if not url_id:
            return {"available": False, "reason": "error"}

        def _attach() -> tuple[dict, bytes]:
            inventory = url_inventory.attach_pages(url_inventory.unpack(packed), pages, identical)
            inventory["texts"] = page_history.notes_of(pages, same)
            return inventory["summary"], url_inventory.pack(inventory)
        summary, data = await asyncio.to_thread(_attach)
        await save_scan_urls(url_id, url_inventory.FORMAT_VERSION, data)
        return {"available": True, "index_age_seconds": age, **summary}
    except Exception as exc:
        logger.warning("URL inventory not kept for job {}: {!r}", job_ref(job_id), exc)
        return {"available": False, "reason": "error"}


async def _keep_favicons(job_id: str, kept: list) -> None:
    """Store the icons the favicon hashing read, and write on each favicon
    finding the number its image is served under ("image", see
    GET /api/s/{url_id}/favicons/{n}). A finding without it shows a
    placeholder. Best effort: an icon that cannot be kept never costs the
    scan, and nothing is asked of archive.org here."""
    if not kept:
        return
    try:
        live = await store.get_job(job_id)
        url_id = live.get("url_id") if live else None
        if not url_id:
            return
        marks, rows = numbered_icons(kept)
        if not rows:
            return
        await save_scan_favicons(url_id, rows)
        for item, n in marks:
            # In a scan of both archives the hashing was handed copies, each
            # pointing at its finding (sources.wayback_favicons).
            target = item.get("_of") if isinstance(item.get("_of"), dict) else item
            target["image"] = n
    except Exception as exc:
        logger.warning("favicons not kept for job {}: {!r}", job_ref(job_id), exc)


def _index_age(cdx_result: dict) -> int | None:
    """Seconds since this index was read from archive.org, None when it has
    just been (no cache involved)."""
    cached_at = cdx_result.get("cached_at")
    return max(0, int(time.time() - cached_at)) if cached_at else None


# ---------------------------------------------------------------------------
# Common Crawl's part of a scan (services/sources.py). None of it runs for a
# Wayback scan, the default and the only kind unless COMMONCRAWL_ENABLED.
# ---------------------------------------------------------------------------

def _require_commoncrawl() -> None:
    from services.cc_politeness import CcError
    if not settings.commoncrawl_enabled:
        raise CcError("Common Crawl is not enabled on this instance", "commoncrawl_disabled")


async def _fetch_cc_index(domain: str, config: ScanConfig | None, *, budget=None,
                          deadline_seconds: float, wait_if_paused: bool,
                          shared: bool = False, on_progress=None) -> dict:
    from services import commoncrawl
    read = commoncrawl.read_index_shared if shared else commoncrawl.read_index
    kwargs = {"date_from": config.date_from if config else None,
              "date_to": config.date_to if config else None,
              "deadline_seconds": deadline_seconds, "wait_if_paused": wait_if_paused}
    if not shared:
        kwargs.update(budget=budget, on_progress=on_progress)
    return await read(domain, **kwargs)


async def _scan_indexes(job_id: str, domain: str, config: ScanConfig | None,
                        use_wb: bool) -> tuple[dict, dict]:
    """The indexes of a scan that reads Common Crawl, read at the same time
    (two servers, two governors). Returns (Wayback answer, Common Crawl
    state). Of a scan of both, one index failing leaves the other to make
    the report, which says so; the scan fails only when neither answered."""
    from services.cc_politeness import CcError, RequestBudget
    _require_commoncrawl()
    cc = {"result": None, "error": None, "wb_error": None, "budget": RequestBudget()}

    async def _progress(done: int, total: int) -> None:
        # The bar moves through the index phase (5 to 10 %); the step keeps
        # its "Fetching snapshots" sentence, which the interface translates.
        await store.update_job(job_id, progress=5 + int(5 * done / max(total, 1)))

    cc_task = asyncio.ensure_future(_fetch_cc_index(
        domain, config, budget=cc["budget"], deadline_seconds=settings.cc_index_deadline_seconds,
        wait_if_paused=True, on_progress=None if use_wb else _progress))
    cdx_result: dict = {"snapshots": [], "total_found": 0}
    try:
        if use_wb:
            try:
                cdx_result = await _fetch_index(domain)
            except Exception as exc:
                cc["wb_error"] = exc
        try:
            cc["result"] = await cc_task
        except CcError as exc:
            cc["error"] = exc
    finally:
        if not cc_task.done():
            cc_task.cancel()
            await asyncio.gather(cc_task, return_exceptions=True)
    if cc["result"] is None:
        if use_wb and cc["wb_error"] is None:
            logger.warning("Common Crawl index unavailable for job {} ({}): Wayback only",
                           job_ref(job_id), cc["error"])
        else:
            raise cc["wb_error"] or cc["error"]
    elif cc["wb_error"] is not None:
        logger.warning("Wayback index unavailable for job {} ({}): Common Crawl only",
                       job_ref(job_id), cc["wb_error"])
    return cdx_result, cc


def _cc_meta(source: str, cc: dict | None, *, selected: int = 0, overlap: int = 0,
             pages: list[dict] | None = None, stats: dict | None = None) -> dict:
    """What a report that read Common Crawl says about its archives: which
    were read (meta.sources), which failed, and Common Crawl's coverage and
    cost (meta.commoncrawl). Empty for a Wayback scan, whose meta is what it
    always was."""
    if cc is None:
        return {}
    failed = {}
    if cc.get("wb_error") is not None:
        failed["wayback"] = classify_failure(cc["wb_error"])[0]
    if cc.get("error") is not None:
        failed["commoncrawl"] = classify_failure(cc["error"])[0]
    read = [s for s in scan_sources.archives_of(source) if s not in failed]
    result = cc.get("result")
    cc_pages = [p for p in (pages or []) if p.get("source") == "commoncrawl"]
    stats = stats or {}
    budget = cc.get("budget")
    out = {
        "source": source,
        "sources": read,
        "commoncrawl": {
            **scan_sources.commoncrawl_coverage(result, failed.get("commoncrawl")),
            "selected": selected,
            # Common Crawl captures of an address and month the Wayback
            # selection already held, not downloaded: one capture counted once.
            "dropped_as_duplicate": overlap,
            "pages_scraped": sum(1 for p in cc_pages if p.get("html") is not None),
            "pages_failed": sum(1 for p in cc_pages if p.get("html") is None),
            "pages_truncated": sum(1 for p in cc_pages if p.get("truncated")),
            "failures": stats.get("failures") or {},
            "stopped": stats.get("stopped") or (result or {}).get("stopped"),
            "requests": dict(budget.by_lane) if budget is not None else {},
            "request_budget": budget.limit if budget is not None else None,
            "budget_exhausted": bool(budget.exhausted) if budget is not None else False,
            # In a report of both archives the page search covers the Wayback
            # pages only: a hit links to a replay, which Common Crawl has not.
            "searchable": source == scan_sources.COMMONCRAWL,
        },
    }
    if failed:
        out["sources_failed"] = failed
    return out


def _cc_selection(cc: dict | None, config: ScanConfig | None,
                  wb_selected: list[dict]) -> tuple[dict | None, list[dict], int]:
    """(filter result, captures to download, captures dropped as already in
    the Wayback selection) for Common Crawl's part of a scan."""
    result = (cc or {}).get("result")
    if not result:
        return None, [], 0
    filtered = filter_snapshots(result.get("snapshots") or [], config)
    capped = scan_sources.cap_selection(filtered["selected"])
    kept, overlap = scan_sources.drop_overlap(capped, wb_selected)
    return filtered, kept, overlap


async def _one_of_each(domain: str, config: ScanConfig | None, chosen: list[dict]):
    """(the captures to ask for, those that share a content, the index they
    were chosen from) of a scan handed its captures. One capture of each
    content, unless the scan was asked for them all (services/same_content.py)."""
    try:
        index = await cached_index(domain)
        if config is not None and (config.depth == "max" or not config.smart_dedup):
            return chosen, [], index
        return (*await asyncio.to_thread(by_content.one_of_each, chosen, index), index)
    except Exception as exc:
        logger.warning("Captures of the same content not told apart, all are asked for: {!r}", exc)
        return chosen, [], None


async def _known_captures(domain: str, index: dict | None, packed: bytes | None, config: ScanConfig | None,
                          selected: list[dict] | None, cc: dict | None, use_wb: bool, pages: list[dict],
                          files: list[dict] = ()):
    """The index the scan holds, as evidence of what became of each value
    (services/known_captures.py), or None. A scan handed its captures has the
    index the scope page read, from this server's cache. Nothing is asked of
    an archive, and a scan is never lost to it."""
    try:
        if not use_wb:
            index = None
        elif index is None:
            index = await cached_index(domain)
        from services.cc_fetch import source_url
        return await asyncio.to_thread(
            known_captures.of_scan, index, packed, config, selected=selected,
            cc_index=(cc or {}).get("result"), cc_address=source_url,
            read=[p["url"] for p in pages if p.get("html") is not None], files=files)
    except Exception as exc:
        logger.warning("Presence not judged, the captures the scan did not read could not be used: {!r}", exc)
        return None


async def _with_files(config: ScanConfig | None, selected: list[dict], same: list[list[dict]],
                      index: dict | None, use_wb: bool, handed: bool):
    """(what is read of the site's files, the captures to ask for, those that
    share a content) of a scan whose captures are chosen. As many captures as
    before: a file takes the place of a page (services/site_files.py). A scan
    that did not ask for the files goes through untouched."""
    if config is None or not config.site_files:
        return None, selected, same
    if not use_wb:
        return site_files.Choice(selected, reason="commoncrawl"), selected, same
    try:
        choice = await site_files.choose_for(selected, index, config, handed=handed)
    except Exception as exc:
        logger.warning("The files of the site are not read, they could not be chosen: {!r}", exc)
        return site_files.Choice(selected, reason="error"), selected, same
    if not choice.files:
        return choice, selected, same
    kept = {(p["timestamp"], p["url"]) for p in choice.pages}
    return (choice, sorted(choice.pages + choice.files, key=lambda s: s["timestamp"]),
            [g for g in same if (g[0]["timestamp"], g[0]["url"]) in kept])


def _merge_sources(pages: list[dict], domain: str, accum: dict, cc_accum: dict | None,
                   cat_set, cc: dict) -> dict:
    """Subdomains from each archive's URLs, then one accumulator: the two
    merged when both were read, Common Crawl's tagged as such when it was
    read alone (services/sources.py)."""
    host_rows = ((cc or {}).get("result") or {}).get("host_rows") or []
    if cc_accum is None:
        mine_subdomains(pages + host_rows, domain, accum, cat_set)
        scan_sources.tag_one_source(accum, scan_sources.COMMONCRAWL)
        return accum
    mine_subdomains([p for p in pages if p.get("source") != "commoncrawl"], domain, accum, cat_set)
    mine_subdomains([p for p in pages if p.get("source") == "commoncrawl"] + host_rows,
                    domain, cc_accum, cat_set)
    return scan_sources.merge_accums(accum, cc_accum)


def _copy_findings(*parts):
    """A copy of what is being accumulated, taken while a thread left behind
    on a page may still be writing to it."""
    for tries_left in range(20, 0, -1):
        try:
            return copy.deepcopy(parts)
        except RuntimeError:       # "dictionary changed size during iteration"
            if tries_left == 1:
                raise
            time.sleep(0.05)


async def _scan_pipeline(
    job_id: str, domain: str, start: float,
    config: ScanConfig | None = None,
    selected_snapshots: list[dict] | None = None,
) -> None:
    empty_results = {cat: [] for cat in ALL_CATEGORIES}
    categories = resolve_categories(config)
    searched = categories_searched(categories)
    probe = _probes.get(job_id) or _ScanProbe()
    # Which archives this scan reads (services/sources.py). For a Wayback
    # scan `cc` stays None and every branch below that names Common Crawl
    # is skipped: the scan runs, and asks archive.org, exactly as before.
    source = scan_sources.scan_source(config)
    use_wb = scan_sources.reads_wayback(source)
    use_cc = scan_sources.reads_commoncrawl(source)
    cc: dict | None = None
    cc_selected: list[dict] = []
    cc_overlap = 0
    cc_stats: dict = {}
    begun = time.monotonic()
    overtime = None      # the timer of _OVERTIME_SECONDS, once it runs

    try:
        pages_deduped = 0
        # Breadth of the sample. When the reader chose the captures, the pool
        # they came from is unknown, so no number is given rather than one
        # made up.
        unique_paths = None
        narrow_sample = False
        # Age of the capture index the scan chose its pages from, when it came
        # from this server's cache; None when it was just read, or when the
        # reader chose the captures (the scope page says how old its list is).
        index_age = None
        index_stale = False
        # Why the index was read only in part, None when it was read whole
        # (cdx.py, "partial"): addresses and whole hosts may be missing from
        # what the scan, or the reader, chose from.
        index_partial = None
        # The URL inventory (services/url_inventory.py), compressed, from the
        # index rows the scan already holds; or why there is none.
        inventory, inventory_missing, inventory_age = None, None, None
        # The answer of the index, kept to the end: what it lists and nobody
        # read is what tells a value removed from one not looked at.
        cdx_result = None
        # Of the captures handed to the scan, those that share a content.
        same: list[list[dict]] = []
        # Its scripts, robots.txt and sitemaps, when it was asked to read them.
        files: site_files.Choice | None = None
        if selected_snapshots:
            # Advanced mode: user-selected snapshots ; skip CDX + filter
            await store.update_job(
                job_id, step="Using selected snapshots...", progress=10
            )
            inventory, inventory_missing, inventory_age = await _inventory_of_selection(domain)
            snap_list = [{"timestamp": s["timestamp"], "url": s["url"]} for s in selected_snapshots]
            selected, same, cdx_result = await _one_of_each(domain, config, snap_list)
            index_partial = (cdx_result or {}).get("partial")
            files, selected, same = await _with_files(config, selected, same, cdx_result, use_wb, True)
            # What the archive holds, when the index is there to say. The number
            # of captures handed over is not it: "120 of 120 archived pages".
            total_found = (cdx_result or {}).get("total_found")
            # From the oldest capture to the newest: the API asks for no
            # order, and the first and last received made periods run back.
            oldest = min((s["timestamp"] for s in snap_list), default=None)
            newest = max((s["timestamp"] for s in snap_list), default=None)
            date_first = f"{oldest[:4]}-{oldest[4:6]}" if oldest else None
            date_last = f"{newest[:4]}-{newest[4:6]}" if newest else None
        else:
            # Phase 1: CDX fetch. Bounded the same way as the preflight so a
            # mega-domain (lemonde.fr) returns a diverse sample fast instead of
            # hanging on an unbounded full-index collapse (the cause of scans
            # stuck at "Fetching snapshots from CDX API... 5%"). The filter caps
            # to the scan depth afterwards, so a 25k diverse pull is plenty.
            await store.update_job(
                job_id, step="Fetching snapshots from CDX API...", progress=5
            )
            _index_started = time.monotonic()
            held = archive_rate.hold_remaining()
            if use_wb and 0 < held <= _SCAN_WAITS_OUT_SECONDS:
                # A short pause: the scan waits, where the scope page would
                # be told to come back.
                await asyncio.sleep(held)
            if use_cc:
                cdx_result, cc = await _scan_indexes(job_id, domain, config, use_wb)
            else:
                cdx_result = await _fetch_index(domain)
            probe.phase("index_seconds", time.monotonic() - _index_started)
            index_age = _index_age(cdx_result)
            index_stale = bool(cdx_result.get("stale"))
            index_partial = cdx_result.get("partial")
            if cc is None or (use_wb and cc["wb_error"] is None):
                inventory, inventory_missing, inventory_age = await _inventory_of_index(domain, cdx_result)
            else:
                # The URL inventory is built from the Wayback index rows.
                inventory, inventory_missing, inventory_age = None, (
                    "commoncrawl" if not use_wb else "no_index"), None

            # Phase 2: Filtering
            await store.update_job(
                job_id, step="Selecting diverse snapshots...", progress=10
            )
            # Off the event loop: on a large index the selection takes half a
            # second, during which the server answered nobody.
            filtered = await asyncio.to_thread(filter_snapshots, cdx_result["snapshots"], config)
            cc_filtered = None
            if cc is not None:
                cc_filtered, cc_selected, cc_overlap = await asyncio.to_thread(
                    _cc_selection, cc, config, filtered["selected"])

            if not filtered["selected"] and not cc_selected:
                await store.update_job(
                    job_id,
                    status="completed",
                    progress=100,
                    step="No HTML snapshots found",
                    meta={
                        "domain": domain,
                        "total_snapshots_found": cdx_result["total_found"],
                        **({"index_partial": index_partial} if index_partial else {}),
                        "snapshots_analyzed": 0,
                        "pages_scraped": 0,
                        "pages_failed": 0,
                        "pages_deduped": 0,
                        "pages_attempted": 0,
                        "truncated": False,
                        "truncation_reason": None,
                        "date_first_seen": None,
                        "date_last_seen": None,
                        "extractor": EXTRACTOR,
                        "categories_searched": searched,
                        "scan_duration_seconds": round(time.time() - start, 1),
                        "timings": probe.timings(),
                        "archive": probe.archive(),
                        # No page to read, but the index still lists what
                        # the domain served: documents, files, dead links.
                        "urls": await _keep_inventory(
                            job_id, inventory, inventory_missing, inventory_age, []),
                        **_cc_meta(source, cc),
                    },
                    results=empty_results,
                )
                return

            total_found = cdx_result["total_found"]
            files, selected, same = await _with_files(
                config, filtered["selected"], same,
                None if cc is not None and cc["wb_error"] is not None else cdx_result, use_wb, False)
            date_first = filtered["date_first_seen"]
            date_last = filtered["date_last_seen"]
            pages_deduped = filtered.get("pages_deduped", 0)
            unique_paths = filtered.get("unique_paths")
            narrow_sample = bool(filtered.get("narrow_sample"))
            if cc_filtered is not None:
                # One report over both archives: its span and its counts
                # cover both. The breadth stays the Wayback one when there
                # is one (Common Crawl samples a domain far more thinly).
                total_found += cc["result"]["total_found"]
                pages_deduped += cc_filtered.get("pages_deduped", 0)
                spans = [d for d in (date_first, cc_filtered["date_first_seen"]) if d]
                date_first = min(spans) if spans else None
                spans = [d for d in (date_last, cc_filtered["date_last_seen"]) if d]
                date_last = max(spans) if spans else None
                if not selected:
                    unique_paths = cc_filtered.get("unique_paths")
                    narrow_sample = bool(cc_filtered.get("narrow_sample"))

        # Phase 3: Scraping
        n_selected = len(selected) + len(cc_selected)
        # The period the scan is about to read, before any page of it has been:
        # the page draws its axis, then the layers as they come.
        stamps = [s["timestamp"] for s in (*selected, *cc_selected)]
        period = tuple(f"{ts[:4]}-{ts[4:6]}" for ts in (min(stamps), max(stamps))) if stamps else (None, None)
        # Handed its captures, a scan may have no index: no count of it then.
        history = {"captures": None if cdx_result is None else total_found, "pages": n_selected}

        def _history(accum: dict, other: dict | None = None) -> dict:
            return {**history, **(strata.live(accum, other, period, categories) or {})}

        await store.update_job(
            job_id,
            step=f"Scraping {n_selected} archived pages...",
            progress=15,
            live_history=_history({}),
        )

        # Phases 3+4 OVERLAP: extract pages AS they download instead of waiting for
        # every page first. The scraper (which owns all the anti-block pacing) calls
        # our on_page hook with each finished page; a single consumer batches them
        # onto a worker thread and pushes live per-category counts. So findings
        # appear on the loading page while pages are still downloading, and the
        # CPU-bound extraction overlaps the (rate-limited, mostly-idle) network wait.
        cat_set = set(categories) if categories else None
        file_kinds = files.kinds() if files is not None else {}
        accum = new_accum()
        # Of a scan of both archives, Common Crawl's pages are extracted into
        # an accumulator of their own and merged at the end (_merge_sources).
        cc_accum = new_accum() if (cc is not None and use_wb) else None
        _q: asyncio.Queue = asyncio.Queue()
        _DONE = object()
        # Back-pressure: HTML handed over and not yet extracted. Past the
        # bound _on_page does not return, and the scraper sends no new request
        # until it does (see scrape_snapshots), so a slow extraction slows the
        # download down instead of filling the memory.
        _pending = {"chars": 0}
        _room = asyncio.Event()
        _room.set()

        async def _on_page(p):
            while _pending["chars"] >= _MAX_PENDING_HTML_CHARS:
                _room.clear()
                await _room.wait()
            _pending["chars"] += len(p.get("html") or "")
            await _q.put(p)

        scrape_stats: dict = {}
        _download_started = time.monotonic()
        if cc is not None:
            scrape_task = asyncio.ensure_future(scan_sources.download_all(
                scrape_snapshots, selected, cc_selected, job_id, on_page=_on_page,
                wb_stats=scrape_stats, cc_stats=cc_stats, deadline=_scrape_deadline(start),
                budget=cc["budget"]))
        else:
            scrape_task = asyncio.ensure_future(
                by_content.download(scrape_snapshots, selected, same, job_id, on_page=_on_page, stats=scrape_stats,
                                      deadline=_scrape_deadline(start))
            )
        scrape_task.add_done_callback(lambda _t: _q.put_nowait(_DONE))

        extract_deadline = _extract_deadline(start)
        # Set when the scan is cancelled or fails: the extraction thread
        # cannot be interrupted, and used to finish its whole batch.
        _stop = threading.Event()
        # Pace of the extraction so far, to tell whether a page still fits.
        _pace = {"chars": 0, "seconds": 0.0}
        # What the extraction thread is on: its number, the page of its batch
        # and since when. A thread left behind on a page keeps its number, so
        # it finds out that it is no longer the current one, and stops.
        _work = {"thread": 0, "page": -1, "since": 0.0, "left_behind": 0}
        received: list[dict] = []      # every page the download handed over
        secrets_met: set[str] = set()  # those of all the pages, for the text kept of each

        def _fits(html: str) -> bool:
            """Whether this page can be extracted before the deadline, going
            by the pace measured so far. Checked before the page and not
            after: a thread cannot be stopped, and one very large page
            started a few seconds before the deadline overran it."""
            per_char = (_pace["seconds"] / _pace["chars"]) if _pace["chars"] else _ASSUMED_SECONDS_PER_CHAR
            return time.monotonic() + len(html) * per_char <= extract_deadline

        def _process_batch(batch, number):
            for i, p in enumerate(batch):
                if _work["thread"] != number:
                    return
                if _stop.is_set() or not _fits(p["html"]):
                    # Downloaded, not extracted: counted in the report.
                    p["unextracted"] = True
                    p["html"] = ""
                    continue
                _t0 = time.monotonic()
                _chars = len(p["html"])
                _html = p["html"]
                _work.update(page=i, since=_t0)
                try:
                    if file_kinds and p.get("source") != "commoncrawl":
                        _kind = site_files.reader_of(p, file_kinds)
                        if _kind is not None:
                            p["file"] = _kind
                    process_page(p, domain,
                                 cc_accum if (cc_accum is not None and p.get("source") == "commoncrawl")
                                 else accum, cat_set)
                    # The raw page is not needed past this point: keep only the
                    # visible text the page index stores. The scraper's result
                    # list holds every page until the scan ends, so a 3000-page
                    # scan used to carry all its HTML to the very end.
                    _text = (_searchable_file(_html, p["file"], secrets_met) if p.get("file")
                             else _searchable_text(_html, secrets_met))
                except Exception as exc:
                    # One page never costs the scan: counted as not read.
                    logger.warning("Job {}: page {} not extracted: {!r}", job_ref(job_id), p.get("url"), exc)
                    p["unextracted"] = True
                    _text = ""
                if _work["thread"] != number:
                    return
                p["text"] = _text
                p["html"] = ""
                _pace["chars"] += _chars
                _pace["seconds"] += time.monotonic() - _t0

        def _stalled() -> bool:
            now = time.monotonic()
            late = min(_FINALIZE_RESERVE_SECONDS, settings.scan_timeout_seconds * 0.05) / 4
            return now - _work["since"] > _PAGE_STALL_SECONDS or now > extract_deadline + late

        async def _go_on_without_the_thread() -> None:
            """The extraction thread does not come back: from here on the scan
            works on a copy of what it has accumulated."""
            nonlocal accum, cc_accum
            _work["thread"] += 1
            accum, cc_accum = await asyncio.to_thread(_copy_findings, accum, cc_accum)

        async def _extract(chunk: list) -> None:
            """_process_batch on a worker thread, without waiting for ever on
            a page it does not come back from. That page is counted as not
            read; the next ones are read by another thread. One page used to
            hold the whole scan until its time limit, and lose it."""
            while chunk:
                _work.update(page=-1, since=time.monotonic())
                work = asyncio.ensure_future(
                    asyncio.to_thread(_process_batch, chunk, _work["thread"]))
                work.add_done_callback(lambda w: w.cancelled() or w.exception())
                while True:
                    await asyncio.wait({work}, timeout=_STALL_POLL_SECONDS)
                    if work.done():
                        work.result()
                        return
                    if _stalled():
                        break
                at = max(0, _work["page"])
                _work["left_behind"] += 1
                await _go_on_without_the_thread()
                chunk[at].update(unextracted=True, html="")
                logger.warning(
                    "Job {}: page {} left behind after {:.0f}s of extraction",
                    job_ref(job_id), chunk[at].get("url"), time.monotonic() - _work["since"])
                if _work["left_behind"] >= _MAX_PAGES_LEFT_BEHIND:
                    _stop.set()      # the pages left are marked, not read
                chunk = chunk[at + 1:]

        batch: list = []
        batch_chars = 0
        batch_since = 0.0
        ex_seen = 0
        _preview_at = {"t": 0.0}

        async def _flush():
            nonlocal ex_seen, batch_chars
            if not batch:
                return
            chunk, batch[:] = batch[:], []
            chunk_chars, batch_chars = batch_chars, 0
            try:
                await _extract(chunk)
            finally:
                # Extracted or not, these pages no longer hold their HTML.
                _pending["chars"] -= chunk_chars
                _room.set()
            ex_seen += len(chunk)
            # As the report will count them: the counts of the raw
            # accumulator announced values it then folds into others.
            live_counts = counts_so_far(accum, cc_accum, categories)
            # Don't fight the scraper's step/progress during the overlap; just
            # stream the live counts so findings fill in as pages arrive, and
            # the drawing with them. That one is counted in a thread, like the
            # pages: on a large scan it walks a few tens of thousands of values.
            live = {"live_counts": live_counts}
            try:
                live["live_history"] = await asyncio.to_thread(_history, accum, cc_accum)
            except Exception as exc:
                # A courtesy, like the preview below: it never stops a scan.
                logger.warning("Live history failed for job {}: {}", job_ref(job_id), exc)
            # The first values themselves, now and then. The accumulator is
            # only written by _process_batch, awaited just above, so the copy
            # sees a page fully extracted or not at all.
            now = time.monotonic()
            if now - _preview_at["t"] >= _LIVE_PREVIEW_EVERY:
                _preview_at["t"] = now
                try:
                    live["live_preview"] = await asyncio.to_thread(_live_preview, accum, categories)
                except Exception as exc:
                    # A preview is a courtesy: it never stops a scan.
                    logger.warning("Live preview failed for job {}: {}", job_ref(job_id), exc)
            # Together, so the counts, the drawing and the values agree.
            await store.update_job(job_id, **live)

        # The scrape runs as a separate task, so if the pipeline is cancelled
        # (scan timeout) or the consumer raises, we MUST cancel it too — otherwise
        # it keeps fetching from archive.org and pushing onto a queue no one drains.
        try:
            while True:
                item = await _q.get()
                if item is _DONE:
                    probe.phase("download_seconds", time.monotonic() - _download_started)
                    break
                received.append(item)
                if item.get("html") is not None:
                    if not batch:
                        batch_since = time.monotonic()
                    batch.append(item)
                    batch_chars += len(item["html"])
                if (len(batch) >= 25 or batch_chars >= _BATCH_MAX_HTML_CHARS
                        or (batch and time.monotonic() - batch_since >= _BATCH_MAX_WAIT_SECONDS)):
                    await _flush()
            await _flush()  # tail
        except asyncio.CancelledError:
            _stop.set()
            live = await store.get_job(job_id)
            if (time.monotonic() - begun < settings.scan_timeout_seconds - 0.5
                    or not live or live.get("status") == "cancelled"):
                raise
            # The time limit of the scan, met during the extraction. Every
            # deadline above ends it sooner, unless something held the whole
            # process past them (one call that keeps the interpreter lock).
            # The scan used to be saved as failed with nothing: it is
            # finished instead, with what was extracted.
            task = asyncio.current_task()
            task.uncancel()
            overtime = asyncio.get_running_loop().call_later(_OVERTIME_SECONDS, task.cancel)
            logger.warning("Job {} reached its time limit during the extraction: saving what it has",
                           job_ref(job_id))
            await _go_on_without_the_thread()
        except BaseException:
            _stop.set()
            raise
        finally:
            if not scrape_task.done():
                scrape_task.cancel()
                try:
                    await scrape_task
                except (asyncio.CancelledError, Exception):
                    pass

        if overtime is None:
            pages = scrape_task.result()   # full list (incl. failed pages) for meta/FTS
        else:
            while not _q.empty():
                if (item := _q.get_nowait()) is not _DONE:
                    received.append(item)
            pages = sorted(received, key=lambda p: p.get("timestamp") or "")
            for p in pages:
                if p.get("html"):
                    p.update(unextracted=True, html="")
        # Time spent reading pages, in the extraction thread: it overlaps the
        # download, so the two do not add up to the scan's duration.
        probe.phase("extraction_seconds", _pace["seconds"])
        _finalize_started = time.monotonic()

        pages_scraped = sum(1 for p in pages if p["html"] is not None)
        pages_failed = len(pages) - pages_scraped
        # Pages we skipped because archive.org was refusing this server's IP
        # (hard block), as opposed to genuine archive gaps. Surfaced so the UI
        # can explain an empty scan honestly instead of blaming "archive gaps".
        # Common Crawl's own refusals are counted in meta.commoncrawl.
        pages_blocked = sum(1 for p in pages if p.get("error") == "blocked"
                            and p.get("source") != "commoncrawl")
        # Pages the scan stopped asking for because archive.org cut the
        # connection on nearly every request (scraper._CUTS_TO_GIVE_UP). Not a
        # block of this server and not archive gaps, so counted apart.
        pages_abandoned = sum(1 for p in pages if p.get("error") == "abandoned")
        # Pages never sent to archive.org: this machine's DNS or network failed
        # (scraper.not_reached), on every try or after the scan stopped asking.
        # Neither archive.org's doing nor archive gaps: counted apart too.
        pages_unreachable = sum(1 for p in pages if p.get("error") == "unreachable")
        # Pages the archive answered it does not have (404) or will not give
        # (excluded): the only ones that are gaps of the archive. The others
        # not read failed to download (an error, a timeout, a cut).
        pages_missing = sum(1 for p in pages if p.get("error") in ("http_404", "excluded"))
        # Pages kept without their end: over the size cap, or a transfer that
        # broke off. And pages downloaded that the extraction had no time for.
        pages_truncated = sum(1 for p in pages if p.get("truncated"))
        pages_unextracted = sum(1 for p in pages if p.get("unextracted"))

        # Finalize: subdomains from the CDX URLs (cheap), then convert the
        # accumulator to sorted result lists off the event loop.
        await store.update_job(job_id, step="Extracting OSINT data...", progress=94)
        if cc is not None:
            accum = _merge_sources(pages, domain, accum, cc_accum, cat_set, cc)
        else:
            mine_subdomains(pages, domain, accum, cat_set)
        known = await _known_captures(domain, cdx_result, inventory, config, selected_snapshots, cc, use_wb, pages,
                                      files.files if files is not None else ())
        results = await asyncio.to_thread(finalize_accum, accum, categories, known)
        files_left_out = known.files.left_out if known is not None and known.files is not None else 0
        cdx_result = known = None
        same_content, same_read = identical_captures(accum)
        merge_analytics_ids(results)
        if cc is not None:
            scan_sources.fill_missing_sources(results)
        # Best-effort favicon hashing (breaker-gated, capped). Never fatal.
        # Bounded in time: it waits for rate tokens like any request, so a
        # pause asked by archive.org at the end of a scan used to be able to
        # carry the scan past its timeout, and lose it, for a few icon hashes.
        favicon_seconds = min(
            _FAVICON_MAX_SECONDS,
            start + settings.scan_timeout_seconds - time.time() - _AFTER_FAVICONS_RESERVE_SECONDS,
        )
        # The hashing asks the Wayback Machine for each icon: not for a scan
        # of Common Crawl alone, and only for the icons a Wayback page
        # carried in a scan of both, so archive.org gets no more of these
        # requests than from a Wayback scan of the same pages.
        favicons = results.get("favicons") or []
        if cc is not None:
            favicons = scan_sources.wayback_favicons(favicons) if use_wb else []
        # A few icons only are asked for: not a manifest in place of one.
        favicons = [f for f in favicons if is_image(f)]
        # Stopped from the command line (--keep-partial, Ctrl-C): the person
        # asked for the requests to end, and up to sixteen icons, with their
        # redirects, used to be asked for after that.
        if ((await store.get_job(job_id)) or {}).get("stop_requested"):
            favicon_seconds = 0
        # The icons the hashing reads, kept for the report to show from this
        # server (favicon_hash.keeping): no request is added for them.
        kept_icons: list = []
        try:
            if favicon_seconds > 0 and (cc is None or favicons):
                with keeping_favicons(kept_icons):
                    await asyncio.wait_for(
                        hash_favicons(favicons, domain),
                        timeout=favicon_seconds,
                    )
        except asyncio.TimeoutError:
            logger.info("favicon hashing stopped after {:.0f}s for job {}",
                        favicon_seconds, job_ref(job_id))
        except Exception as exc:
            logger.debug("favicon hashing skipped: {}", exc)
        if cc is not None:
            scan_sources.keep_favicon_hashes(favicons, results)
        await _keep_favicons(job_id, kept_icons)
        results["highlights"] = await asyncio.to_thread(compute_highlights, results, domain)
        # The inventory lists the Wayback index: what the scan did with each
        # of its addresses is told by the Wayback pages.
        twins = same_captures(accum)
        urls_meta = await _keep_inventory(
            job_id, inventory, inventory_missing, inventory_age,
            pages if cc is None else [p for p in pages if p.get("source") != "commoncrawl"], same_read,
            twins)
        inventory = None
        probe.phase("finalize_seconds", time.monotonic() - _finalize_started)
        _search_index_started = time.monotonic()

        # Index the visible text of each scraped page for full-text search
        # (search the archived CONTENT, not just the pivots). Best-effort and
        # capped; never fatal to the scan.
        pages_indexed = None
        # Until the index is written, nothing is searchable.
        search_partial = True
        try:
            live = await store.get_job(job_id)
            _uid = live.get("url_id") if live else None
            if _uid:
                # The text was taken from each page as it was extracted.
                # In a report of both archives a hit must open a Wayback
                # replay: Common Crawl's pages are left out of the search
                # (meta.commoncrawl.searchable).
                fts_rows = [
                    (p.get("timestamp", ""), mask_url_passwords(p.get("url") or ""), p["text"])
                    for p in pages if p.get("text")
                    and not (use_wb and p.get("source") == "commoncrawl")
                ]
                # Over the cap, spread the indexed pages across the whole
                # period. Pages come in date order, and keeping the first
                # ones meant a long history was searchable only in its
                # first months.
                capped = len(fts_rows) > FTS_MAX_PAGES
                fts_rows = await asyncio.to_thread(
                    _hide_from_every_page, _evenly_spaced(fts_rows, FTS_MAX_PAGES), set(secrets_met))
                pages_indexed = await index_scan_pages(_uid, fts_rows)
                search_partial = capped
        except Exception as exc:
            logger.debug("page-text indexing skipped for job {}: {}", job_ref(job_id), exc)
        probe.phase("search_index_seconds", time.monotonic() - _search_index_started)

        # Coverage. `snapshots_analyzed` has always been the SELECTED count, not
        # the fetched one, so a scan that stopped at the wall-clock budget looked
        # complete while covering a fraction of its own selection. Record the
        # gap rather than leaving the reader to subtract two numbers whose
        # meaning is not obvious.
        pages_attempted = len(pages)
        selected_total = len(selected) + len(cc_selected)
        if selected_snapshots:
            pages_deduped = len(selected_snapshots) - len(selected)
        truncated = pages_attempted < selected_total
        truncation_reason = None
        if truncated:
            # Common Crawl's request budget and its share of the deadline
            # stop its download the way the scrape budget stops the Wayback
            # one; meta.commoncrawl.stopped says which.
            truncation_reason = (
                "scrape_budget"
                if scrape_stats.get("budget_exhausted") or cc_stats.get("budget_exhausted")
                else "incomplete"
            )
            logger.info(
                "Partial coverage for job {}: {}/{} selected snapshots fetched ({})",
                job_ref(job_id), pages_attempted, selected_total, truncation_reason,
            )
        elif pages_unextracted:
            # Every page was asked for, but the scan ran out of time to read
            # them all. Saved as partial instead of lost at the timeout.
            truncated = True
            truncation_reason = "extract_budget"
            logger.warning(
                "Extraction deadline reached for job {}: {} downloaded pages not extracted",
                job_ref(job_id), pages_unextracted,
            )
        duration = round(time.time() - start, 1)
        meta = {
            "domain": domain,
            "total_snapshots_found": total_found,
            "snapshots_analyzed": selected_total,
            "pages_scraped": pages_scraped,
            "pages_failed": pages_failed,
            "pages_blocked": pages_blocked,
            "pages_abandoned": pages_abandoned,
            "pages_unreachable": pages_unreachable,
            "pages_missing": pages_missing,
            "pages_truncated": pages_truncated,
            "pages_unextracted": pages_unextracted,
            # Pages the extractor read only in part: text over the size limit,
            # categories skipped when a page ran out of time, values dropped
            # by the per-page ceiling. All zero and empty on an ordinary scan.
            # A value last seen on such a page is not proof that it was removed.
            # Then what a report leaves out for its size: texts cut short,
            # contexts, forms and names past the few kept (extractor/kept.py).
            "extraction": {**summarize_extraction_limits(pages, files_left_out), **left_out(results)},
            # Captures read that are not the page of the site (an anti-robot
            # screen, an outage, an empty application shell), by kind: they
            # prove nothing about the values they lack.
            "pages_inconclusive": dict(Counter(
                p["not_the_page"] for p in pages if p.get("not_the_page"))),
            # What the download cost archive.org: requests sent, redirect
            # hops and retries included, and connections opened.
            "requests_sent": scrape_stats.get("requests"),
            "connections_opened": scrape_stats.get("connections"),
            # Pages archive.org answered with another capture than the one
            # asked for, each dated by the capture received.
            "pages_redated": scrape_stats.get("redated", 0),
            # Of the pages scraped, those an earlier scan had left on this
            # server's disk, not asked for again. Absent when the page cache
            # is off (services/page_cache.py).
            **({"pages_from_cache": scrape_stats["from_cache"]} if "from_cache" in scrape_stats else {}),
            "pages_deduped": pages_deduped,
            # Captures not downloaded that have the content of one that was
            # read, and so count as read at their date; and the day of the
            # last capture read, those included.
            "pages_same_content": same_content,
            "last_read": last_read(capture_table(accum)),
            "pages_attempted": pages_attempted,
            # Of a scan asked to read the scripts, robots.txt and sitemaps:
            # how many, in place of how many pages, and why others were not.
            # They are counted among the pages above, being requests like them.
            # With, as "captures", how many rows of the captures table are
            # files: the report counts its pages read against an index of
            # pages, and with the files it said more were read than it holds.
            **({"site_files": {**site_files.meta_of(files, pages),
                               "captures": _file_captures(pages, twins)}} if files is not None else {}),
            # How many pages the content search covers, and whether the cap
            # (FTS_MAX_PAGES) left some out, so the report can say so.
            # Pages without visible text are never indexed and do not make
            # the search partial.
            "pages_indexed": pages_indexed,
            "search_partial": search_partial,
            # The text of a page is kept line by line (services/page_lines.py):
            # it was one long line before, which the comparison of two captures
            # reads another way.
            "text_lines": True,
            # Which version of the extractors read the pages: two scans made
            # by two of them differ without the site having changed.
            "extractor": EXTRACTOR,
            "truncated": truncated,
            "truncation_reason": truncation_reason,
            # How many distinct addresses this report covers, and whether that
            # breadth is too small for the coverage to mean anything. See
            # filters.is_narrow_sample.
            "unique_paths": unique_paths,
            "narrow_sample": narrow_sample,
            "index_age_seconds": index_age,
            "index_stale": index_stale,
            **({"index_partial": index_partial} if index_partial else {}),
            "date_first_seen": date_first,
            "date_last_seen": date_last,
            # An empty category that is not here was not searched. One that
            # collects personal data can be turned on or off during the scan:
            # only searched if it was on from its start to its end.
            "categories_searched": [c for c in categories_searched(categories) if c in searched],
            # The URL inventory: totals by state and kind, per year, and how
            # it was built (see services/url_inventory.py); the addresses are
            # listed by /api/s/{url_id}/urls.
            "urls": urls_meta,
            "scan_duration_seconds": duration,
            # How many entities the scan actually produced. db.admin_recent_jobs
            # already read meta["total_findings"], but nothing ever wrote it, so
            # the admin panel and My scans both showed a blank where the number
            # belongs. Counted here, once, instead of re-parsing the whole
            # results blob on every listing.
            "total_findings": sum(
                len(v) for k, v in results.items()
                if k in ALL_CATEGORIES and isinstance(v, list)
            ),
            # The outline of the site, for the list of scans: how many values
            # were seen from one year (or quarter) to another.
            "strata": strata.stored(results),
            # Where the time went, in seconds per phase, and what the scan
            # cost archive.org: see _ScanProbe.
            "timings": probe.timings(),
            "archive": probe.archive(scrape_stats),
            # Absent from a Wayback scan: which archives were read, and
            # Common Crawl's coverage and cost (see _cc_meta).
            **_cc_meta(source, cc, selected=len(cc_selected), overlap=cc_overlap,
                       pages=pages, stats=cc_stats),
        }

        await store.update_job(
            job_id,
            status="completed",
            progress=100,
            step="Scan complete",
            meta=meta,
            results=results,
            pages=capture_table(accum),
        )
        logger.info("Scan completed for job {} in {}s", job_ref(job_id), duration)

    except Exception as exc:
        logger.error("Scan pipeline error for job {}: {}", job_ref(job_id), exc)
        raise
    finally:
        if overtime is not None:
            overtime.cancel()


# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------

# The first values of a running scan, for its page (live_preview). Computed
# on a copy of the accumulator by the same finalize_accum as the report, so
# they are masked and filtered as the report will be: a URL password masked,
# personal categories left out unless the scan asked for them. At most once
# every _LIVE_PREVIEW_EVERY seconds: the copy and the finalisation cost a
# little CPU on a large scan.
_LIVE_PREVIEW_EVERY = 15.0
_LIVE_PREVIEW_PER_CAT = 3
_LIVE_PREVIEW_MAX_CHARS = 300


def _live_preview(accum: dict, categories: list[str] | None) -> dict:
    """{category: {"n": count, "top": [item, ...]}} of the findings so far.

    The accumulator is copied first: finalize_accum works in place, and the
    scan goes on adding to it. Each item keeps its plain fields only, strings
    cut at _LIVE_PREVIEW_MAX_CHARS: the page needs a value to show, not the
    sources and contexts the report carries. Nor its captures: their numbers
    change with every page that comes in, and the table they point into is
    only known at the end."""
    partial = copy.deepcopy(accum)
    forget_captures(partial)
    results = finalize_accum(partial, categories)
    merge_analytics_ids(results)
    out: dict = {}
    for cat, items in results.items():
        if not items:
            continue
        top = []
        for item in items[:_LIVE_PREVIEW_PER_CAT]:
            top.append({k: (v[:_LIVE_PREVIEW_MAX_CHARS] if isinstance(v, str) else v)
                        for k, v in item.items()
                        if v is None or isinstance(v, (str, int, float, bool))})
        out[cat] = {"n": len(items), "top": top}
    return out


def _assemble_preflight(snapshots: list[dict], domain: str) -> PreflightResponse:
    """Group CDX snapshots into the preflight payload. Pure CPU (no I/O), run via
    asyncio.to_thread so it never blocks the event loop."""
    from urllib.parse import urlparse as _urlparse

    # Only what a scan request accepts back (models.SnapshotRef): a capture the
    # picker offers but the scan refuses failed the whole scan, not that page.
    html_snaps = [
        s for s in snapshots
        if s.get("mimetype") == "text/html" and snapshot_url_problem(s["url"]) is None
    ]
    html_snaps.sort(key=lambda s: s["timestamp"])

    unique_paths: set[str] = set()
    unique_content: set[tuple[str, str]] = set()
    by_path: dict[str, list[dict]] = {}
    contents = {(s["timestamp"], s["url"]): n for s, n in zip(html_snaps, by_content.numbered(html_snaps))}
    for snap in html_snaps:
        path = _normalize_path(snap["url"])
        unique_paths.add(path)
        digest = snap.get("digest")
        if digest:
            unique_content.add((path, digest))
        by_path.setdefault(path, []).append(snap)

    if html_snaps:
        first_ts = html_snaps[0]["timestamp"]
        last_ts = html_snaps[-1]["timestamp"]
        date_first = f"{first_ts[:4]}-{first_ts[4:6]}"
        date_last = f"{last_ts[:4]}-{last_ts[4:6]}"
    else:
        date_first = None
        date_last = None

    suggested_cap = _compute_cap(len(unique_paths), len(html_snaps))

    # Build path groups for Advanced mode
    path_groups: list[PathGroup] = []
    for path, snaps in by_path.items():
        snaps.sort(key=lambda s: s["timestamp"])
        path_groups.append(PathGroup(
            path=path,
            score=_score_path(path),
            count=len(snaps),
            first=snaps[0]["timestamp"],
            last=snaps[-1]["timestamp"],
            snapshots=[
                SnapshotDetail(
                    timestamp=s["timestamp"],
                    url=s["url"],
                    digest=s.get("digest"),
                    content=contents[s["timestamp"], s["url"]],
                )
                for s in snaps
            ],
        ))
    path_groups.sort(key=lambda g: (-g.score, g.path))

    # Build subdomain groups for scope selection
    by_subdomain: dict[str, list[dict]] = {}
    for snap in html_snaps:
        try:
            host = _urlparse(snap["url"]).hostname or domain
        except (ValueError, KeyError):
            host = domain
        by_subdomain.setdefault(host, []).append(snap)

    subdomain_groups = []
    for sub, snaps in sorted(by_subdomain.items()):
        snaps.sort(key=lambda s: s["timestamp"])
        subdomain_groups.append(SubdomainGroup(
            subdomain=sub,
            snapshot_count=len(snaps),
            first=f"{snaps[0]['timestamp'][:4]}-{snaps[0]['timestamp'][4:6]}",
            last=f"{snaps[-1]['timestamp'][:4]}-{snaps[-1]['timestamp'][4:6]}",
        ))
    subdomain_groups.sort(key=lambda g: -g.snapshot_count)

    return PreflightResponse(
        domain=domain,
        total_snapshots=len(snapshots),
        html_snapshots=len(html_snaps),
        unique_paths=len(unique_paths),
        unique_content=len(unique_content) if unique_content else len(html_snaps),
        date_range=DateRange(first=date_first, last=date_last),
        # cap 0 (no archived snapshots) is not a valid ScanConfig cap; fall back
        # to None (adaptive default) so an empty domain returns a clean preflight
        # instead of a 500 that the UI shows as "Internal Server Error".
        suggested_config=ScanConfig(cap=suggested_cap or None),
        path_groups=path_groups,
        subdomain_groups=subdomain_groups,
    )


# Preflights being assembled at the same time. Grouping 15 000 captures into
# the answer takes about a second of CPU and tens of MB; eight at once used
# 334 MB and held the event loop for a second (measured), on a route anyone
# can call. The others wait their turn.
_ASSEMBLY_CONCURRENCY = 2
_assembly_sem: asyncio.Semaphore | None = None


def _get_assembly_sem() -> asyncio.Semaphore:
    # Bound to the running loop, like scraper._get_global_sem.
    global _assembly_sem
    loop = asyncio.get_running_loop()
    if _assembly_sem is None or getattr(_assembly_sem, "_wt_loop", None) is not loop:
        _assembly_sem = asyncio.Semaphore(_ASSEMBLY_CONCURRENCY)
        _assembly_sem._wt_loop = loop
    return _assembly_sem


_PREFLIGHT_TURN_WAIT_SECONDS = 10.0


async def _preflight_index(domain: str) -> dict:
    """The index a preflight shows. One held in the cache is served before
    the turn is asked for: it costs archive.org nothing, and while another
    WayTrace process of this machine had the turn (a command-line scan, up
    to an hour) the scope page waited 10 s and answered 503 even for a
    domain in the cache. When the turn stays busy, an earlier answer is
    served if one is kept. Raises ArchiveBusy otherwise."""
    from services import cdx
    held = await cdx._load_cache(domain, ttl=cdx._CACHE_TTL_SECONDS)
    if held is not None:
        return held
    try:
        async with archive_lock.archive_turn(wait_seconds=_PREFLIGHT_TURN_WAIT_SECONDS):
            return await _fetch_index(domain)
    except archive_lock.ArchiveBusy:
        held = await cached_index(domain)
        if held is None:
            raise
        return held


def _paused_detail(message: str) -> dict:
    """The body of a 503 while archive.org is left alone, and for how long:
    the breaker's pause, the index's own, or the one a Retry-After asked for."""
    if archive_health.is_open():
        message = archive_health.status()["message"]
    return {"error": "archive_paused", "message": message,
            "retry_after": max(archive_health.seconds_remaining(),
                               archive_health.index_seconds_remaining(),
                               int(archive_rate.hold_remaining()))}


@router.post("/scan/preflight", response_model=PreflightResponse)
async def scan_preflight(body: JobCreate, request: Request, response: Response = None):
    """Lightweight CDX probe. bounded so a flaky archive.org returns a
    fast 502 instead of letting the UI spinner sit for 8 minutes.

    The breaker is no longer looked at first: an index held in the cache
    costs archive.org nothing and is served while scanning is paused.
    fetch_cdx_snapshots reads the cache before anything else and refuses to
    send a request while the breaker is open.
    """
    source = scan_sources.scan_source(body.config)
    if source != scan_sources.WAYBACK:
        return await _preflight_with_commoncrawl(body, request, response, source)
    try:
        # A preflight does not wait long for another WayTrace process on this
        # machine (a command-line scan) to give up its turn: it says so.
        cdx_result = await _preflight_index(body.domain)
    except archive_lock.ArchiveBusy:
        raise HTTPException(
            status_code=503,
            detail={"error": "archive_busy_local",
                    "message": "Another WayTrace process on this machine is using archive.org "
                               "(a command-line scan, most likely). Try again once it has finished.",
                    "retry_after": 60},
        )
    except RuntimeError as exc:
        # The code and its sentence, as a failed scan records them. The raw
        # exception used to be the message, archive URL included, followed by
        # advice to launch the scan, which sends the same request with the
        # same budget.
        code, message = classify_failure(exc)
        if code == "archive_paused":
            # Nothing was sent. Same answer as before for a paused archive.
            raise HTTPException(status_code=503, detail=_paused_detail(message))
        detail = {"error": code, "message": message}
        wait = seconds_before_asking_again(body.domain)
        if wait:
            # Until then the same answer comes back at once, with nothing sent:
            # the page says when a new try is worth it.
            detail["retry_after"] = wait
        raise HTTPException(status_code=502, detail=detail)

    # How old the list is, for a page that wants to say so: 0 when it was
    # just read from archive.org, and "stale" when it is an earlier answer
    # served because the index did not give a new one.
    if response is not None:
        age = _index_age(cdx_result)
        response.headers["X-Index-Age"] = str(age or 0)
        response.headers["X-Index-Source"] = (
            "live" if age is None else "stale-cache" if cdx_result.get("stale") else "cache")

    # Building the response (grouping up to 15k snapshots + thousands of Pydantic
    # models) is pure CPU; run it off the event loop so a cache-primed flood of
    # preflights can't pin the single worker.
    async with _get_assembly_sem():
        return await asyncio.to_thread(_assemble_preflight, cdx_result["snapshots"], body.domain)


def _refuse_commoncrawl_disabled() -> None:
    if not settings.commoncrawl_enabled:
        raise HTTPException(
            status_code=422,
            detail={"error": "commoncrawl_disabled",
                    "message": "Common Crawl is not enabled on this instance."},
        )


# One Common Crawl index reading at a time per client address: the index is a
# small shared server, and a preflight is open to anyone. A second look from
# the same address waits for the first; two looks at the same domain share
# one reading (commoncrawl.read_index_shared).
_cc_preflight_locks: dict[str, asyncio.Lock] = {}


@asynccontextmanager
async def _cc_preflight_turn(client_ip: str):
    from services.ip_utils import rate_key
    key = rate_key(client_ip)
    lock = _cc_preflight_locks.get(key)
    if lock is None:
        lock = _cc_preflight_locks[key] = asyncio.Lock()
    try:
        async with lock:
            yield
    finally:
        if not lock.locked() and _cc_preflight_locks.get(key) is lock:
            _cc_preflight_locks.pop(key, None)


async def _preflight_with_commoncrawl(body: JobCreate, request: Request, response: Response | None,
                                      source: str) -> PreflightResponse:
    """The preflight of a scan that reads Common Crawl: what each archive
    holds. Common Crawl's index is read for cc_preflight_deadline_seconds at
    most, and only what is not already kept; a reading cut short says so
    (sources.commoncrawl.partial) and leaves what it read to the scan.
    Common Crawl being paused or failing is reported in the answer, never as
    an error: the cached part is still worth showing."""
    from services.cc_politeness import CcError
    _refuse_commoncrawl_disabled()
    if body.selected_snapshots:
        raise HTTPException(status_code=422, detail={
            "error": "selection_unsupported",
            "message": "Choosing captures one by one is only offered for the Wayback Machine."})
    use_wb = scan_sources.reads_wayback(source)
    cc_result, cc_error = None, None

    async def _cc() -> None:
        nonlocal cc_result, cc_error
        try:
            # And this machine's turn, as for archive.org: a command-line scan
            # reading Common Crawl has governors of its own, whose rates would
            # add up with this server's.
            async with _cc_preflight_turn(get_client_ip(request)), archive_lock.archive_turn(
                    wait_seconds=_PREFLIGHT_TURN_WAIT_SECONDS):
                cc_result = await _fetch_cc_index(
                    body.domain, body.config, shared=True, wait_if_paused=False,
                    deadline_seconds=settings.cc_preflight_deadline_seconds)
        except CcError as exc:
            cc_error = classify_failure(exc)[0]
        except archive_lock.ArchiveBusy:
            cc_error = "commoncrawl_unreachable"
        except Exception as exc:     # never a 500 for the second archive
            logger.warning("Common Crawl preflight for {} failed: {!r}", body.domain, exc)
            cc_error = "commoncrawl_unreachable"

    cc_task = asyncio.ensure_future(_cc())
    cdx_result = None
    try:
        if use_wb:
            try:
                cdx_result = await _preflight_index(body.domain)
            except archive_lock.ArchiveBusy:
                raise HTTPException(status_code=503, detail={
                    "error": "archive_busy_local",
                    "message": "Another WayTrace process on this machine is using archive.org "
                               "(a command-line scan, most likely). Try again once it has finished.",
                    "retry_after": 60})
            except RuntimeError as exc:
                code, message = classify_failure(exc)
                if code == "archive_paused":
                    raise HTTPException(status_code=503, detail=_paused_detail(message))
                raise HTTPException(status_code=502, detail={"error": code, "message": message})
        await cc_task
    finally:
        if not cc_task.done():
            # The reading is shared and goes on for whoever else waits on it.
            cc_task.cancel()
            await asyncio.gather(cc_task, return_exceptions=True)

    if response is not None and cdx_result is not None:
        age = _index_age(cdx_result)
        response.headers["X-Index-Age"] = str(age or 0)
        response.headers["X-Index-Source"] = (
            "live" if age is None else "stale-cache" if cdx_result.get("stale") else "cache")
    main = cdx_result["snapshots"] if cdx_result is not None else (cc_result or {}).get("snapshots") or []
    async with _get_assembly_sem():
        answer = await asyncio.to_thread(_assemble_preflight, main, body.domain)
    answer.suggested_config = answer.suggested_config.model_copy(update={"source": source})
    answer.sources = {"commoncrawl": scan_sources.commoncrawl_coverage(cc_result, cc_error)}
    if cdx_result is not None:
        answer.sources["wayback"] = scan_sources.coverage(cdx_result["snapshots"])
    return answer


# ---------------------------------------------------------------------------
# Scan CRUD
# ---------------------------------------------------------------------------

def _apply_hosted_ceiling(
    config: ScanConfig | None, sel_snaps: list[dict] | None
) -> tuple[ScanConfig | None, list[dict] | None]:
    """Bound a scan to the hosted snapshot ceiling (settings.hosted_snapshot_ceiling).

    On the hosted service this keeps archive.org load and scan time bounded while
    the selection stays representative (year-proportional). ceiling == 0 means
    no ceiling — the self-hosted / local mode, which can scan a domain in full.

    - user-selected snapshots over the ceiling are trimmed to a representative
      year-proportional subset (not just the newest N),
    - otherwise an explicit per-scan cap is clamped down; a missing cap is left
      to the depth, which filter_snapshots bounds by the ceiling.
    """
    ceiling = settings.hosted_snapshot_ceiling
    if not ceiling or ceiling <= 0:
        return config, sel_snaps
    if sel_snaps:
        if len(sel_snaps) > ceiling:
            sel_snaps = _allocate_budget_by_year(sel_snaps, ceiling)
        return config, sel_snaps
    # A missing cap stays missing: each depth has its own (quick: 500), and
    # filter_snapshots bounds it by the ceiling. Filling it in with the
    # ceiling made a quick scan read up to the ceiling.
    if config is None or config.cap is None:
        return config, sel_snaps
    if config.cap > ceiling:
        return config.model_copy(update={"cap": ceiling}), sel_snaps
    return config, sel_snaps


@router.post("/scan", response_model=ScanCreateResponse)
async def create_scan(body: JobCreate, request: Request):
    # Who owns the scan about to be created. None on the self-hosted build,
    # which has no accounts. Every deduplication lookup below is scoped to this
    # value: a scan never crosses an account boundary, because on this service
    # the domain itself is the sensitive part.
    owner_id: int | None = None
    # The archive the scan reads. Anything but the Wayback Machine is refused
    # unless COMMONCRAWL_ENABLED is set, before any lookup or request.
    source = scan_sources.scan_source(body.config)
    if source != scan_sources.WAYBACK:
        _refuse_commoncrawl_disabled()
        if body.selected_snapshots:
            raise HTTPException(status_code=422, detail={
                "error": "selection_unsupported",
                "message": "Choosing captures one by one is only offered for the Wayback Machine."})
    # The options asked for, None when they are the defaults. A request with
    # options of its own (a period, some categories, a depth) is answered only
    # by a scan made with those very options, in flight or kept: one made with
    # others did not look for what is asked.
    asked, _ = _apply_hosted_ceiling(body.config, None)
    if asked is not None and asked == ScanConfig(source=source):
        asked = None
    # Guardrail: if this caller already has this domain in flight, attach them
    # to that scan instead of doubling the archive.org load (double submit, two
    # tabs, a refresh mid-queue).
    if not body.force and not body.selected_snapshots:
        live_same = await store.find_live_job_for_domain(body.domain, owner_id, source, asked)
        if live_same is not None:
            return ScanCreateResponse(
                job_id="", url_id=live_same["url_id"],
                url=f"/s/{live_same['url_id']}", status=live_same["status"],
                position=store.get_position(live_same["id"]) or 0,
                eta_seconds=store.get_eta_seconds(live_same["id"]),
                reused=True, live=True,
                retention_days=settings.scan_retention_days,
            )

    # Guardrail: if this caller already has a recent completed scan of this
    # domain, return it instead of re-scanning, which would re-hammer
    # archive.org for data they already hold. "Scan more" sets force=True to run
    # a fresh, denser scan. Scoped to the caller: another account's scan of the
    # same domain is none of their business, and its existence is itself the
    # disclosure.
    # Nor when it asks for the files of the site: the report kept may have been
    # made without them. Nor with other options than those asked for (above).
    if not body.force and not body.selected_snapshots and not (body.config and body.config.site_files):
        from db import find_recent_scan_for_domain
        options = asked.model_dump_json() if asked is not None else None
        try:
            existing = await find_recent_scan_for_domain(body.domain, owner_id, source, options)
        except Exception as exc:   # never let a lookup failure block a scan
            logger.debug("reuse lookup skipped: {}", exc)
            existing = None
        if existing:
            return ScanCreateResponse(
                job_id="", url_id=existing["url_id"],
                url=f"/s/{existing['url_id']}", status="completed",
                position=0, eta_seconds=0, reused=True,
                retention_days=settings.scan_retention_days,
                # Read by an earlier version of the extractors: what this one
                # corrected is still in it, and a new scan would differ.
                older_reading=existing.get("extractor") != EXTRACTOR,
            )

    # archive.org circuit breaker open, and scans not kept in the queue
    # meanwhile: refuse fast, queue nothing, send no request. A scan of
    # Common Crawl alone asks archive.org nothing and is not held by it; a
    # pause of Common Crawl's own is waited out by the scan.
    if not _PAUSED_SCANS_WAIT_IN_QUEUE and scan_sources.reads_wayback(source) and (
            archive_health.is_open() or archive_rate.hold_remaining() > _SCAN_WAITS_OUT_SECONDS):
        raise HTTPException(status_code=503, detail=_paused_detail(classify_failure(
            RuntimeError("cooling down"))[1]))
    if body.config and body.config.categories is not None:
        invalid = [c for c in body.config.categories if c not in ALL_CATEGORIES]
        if invalid:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid categories: {', '.join(invalid)}",
            )

    sel_snaps = None
    if body.selected_snapshots:
        # Every selected snapshot must belong to the scanned domain (or a
        # subdomain). Otherwise a client could hand-craft a request to make the
        # server fetch archived copies of an unrelated host through Wayback.
        dom = body.domain.lower()
        for s in body.selected_snapshots:
            host = (urlparse(s.url).hostname or "").lower()
            if not (host == dom or host.endswith("." + dom)):
                raise HTTPException(
                    status_code=422,
                    detail=f"Snapshot URL is not on the scanned domain: {s.url}",
                )
        sel_snaps = [{"timestamp": s.timestamp, "url": s.url} for s in body.selected_snapshots]

    # Bound the scan to the hosted ceiling (no-op when self-hosted/local).
    scan_config, sel_snaps = _apply_hosted_ceiling(body.config, sel_snaps)

    # archive.org left alone: the scan waits in the queue, even with a slot
    # free, and nothing is sent for it before the worker starts it. Launched
    # although its index failed a moment ago ("launch anyway" on the scope
    # page), it waits until the index may be asked again: started at once,
    # it would fail at once with the same answer.
    not_before, held = None, False
    if _PAUSED_SCANS_WAIT_IN_QUEUE:
        if scan_sources.reads_wayback(source) and not sel_snaps:
            wait = seconds_before_asking_again(body.domain)
            not_before = time.monotonic() + wait if wait else None
        held = background_tasks.keeps_waiting({
            "status": "queued", "config": scan_config, "selected_snapshots": sel_snaps,
            "not_before": not_before})

    client_ip = get_client_ip(request)
    try:
        res = await store.create_job(
            body.domain,
            client_ip=client_ip,
            config=scan_config,
            selected_snapshots=sel_snaps,
            held=held,
            not_before=not_before,
        )
    except PerIpLimitError:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "per_ip_limit",
                "limit": settings.max_active_per_ip,
                "message": "You already have the maximum number of scans in flight from this connection.",
            },
        )
    except QueueFullError:
        avg = int(store.avg_scan_seconds)
        raise HTTPException(
            status_code=503,
            detail={
                "error": "service_full",
                "queue_size": settings.max_queue_total,
                "eta_seconds": avg,
                "message": "Service is full. Try again in a few minutes.",
            },
            headers={"Retry-After": str(avg)},
        )

    # If the job slotted directly into active (position == 0), no worker tick
    # is needed, dispatch run_scan right away. Jobs that landed in waiting
    # are picked up by the queue worker as slots free.
    if res["position"] == 0:
        asyncio.create_task(run_scan(res["job_id"]))

    return ScanCreateResponse(
        job_id=res["job_id"],
        url_id=res["url_id"],
        url=f"/s/{res['url_id']}",
        status=res["status"],
        position=res["position"],
        eta_seconds=res["eta_seconds"],
    )


async def _finished_job(job_id: str) -> dict | None:
    """A job that has ended and left the in-memory queue, in the shape of a
    live one, or None when there is no such saved job.

    A job is dropped from memory the moment it is saved (store.finish_job),
    and these two routes only ever looked in memory: a client polling
    /api/jobs/{id} saw its scan turn into a 404 as it completed, and the
    stream ended on `expired` instead of `complete`. The saved row answers
    from then on, for as long as the scan is kept."""
    from db import get_job_by_job_id
    from routers.public import _is_expired
    try:
        row = await get_job_by_job_id(job_id)
    except Exception as exc:   # no database (tests, a failed start): not found
        logger.debug("saved job lookup skipped: {}", exc)
        return None
    if row is None or _is_expired(row.get("expires_at")):
        return None
    if row.get("status") not in ("completed", "failed"):
        # Queued or running on disk and absent from memory: a job waiting to
        # be restored after a restart. Nothing final to report.
        return None
    done = row["status"] == "completed"
    return {
        "id": job_id,
        "url_id": row["url_id"],
        "domain": row["domain"],
        "status": row["status"],
        "progress": 100 if done else 0,
        "step": "Scan complete" if done else "Scan failed",
        "created_at": row["created_at"],
        "updated_at": row.get("completed_at") or row["created_at"],
        "meta": row.get("meta"),
        "results": row.get("results"),
    }


@router.get("/jobs/{job_id}", response_model=JobStatus)
async def get_job_status(job_id: str):
    job = await store.get_job(job_id)
    if job is None:
        job = await _finished_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found or expired")
    pos = store.get_position(job_id) if job.get("status") == "queued" else None
    allowed = set(JobStatus.model_fields.keys())
    payload = {k: v for k, v in job.items() if k in allowed}
    # Same rule as /api/s/{url_id}: the failure code is the reader's, the
    # exception text behind it ("error_detail") is the operator's and stays in
    # the database. Imported here because the two routers are otherwise
    # independent of each other.
    from routers.public import _public_meta
    if "meta" in payload:
        payload["meta"] = _public_meta(payload["meta"])
    return JobStatus(
        **payload,
        position=pos,
        eta_seconds=store.get_eta_seconds(job_id) if pos else None,
        total_in_queue=len(store.waiting),
        held=background_tasks.held_for(job),
    )


# ---------------------------------------------------------------------------
# SSE streaming
# ---------------------------------------------------------------------------

@router.get("/jobs/{job_id}/stream")
async def stream_job_status(job_id: str, request: Request):
    """SSE endpoint for real-time job progress updates."""
    job = await store.get_job(job_id)
    if job is None and await _finished_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found or expired")
    from routers.public import _public_meta

    # The id a reconnecting client last saw, so the numbering goes on from
    # there. The header is the client's to write: anything but a number we
    # could have handed out used to end in a 500 (int() on "abc"), and is now
    # read as a first connection.
    resume_from = request.headers.get("last-event-id", "")
    last_event_id = (int(resume_from)
                     if resume_from.isascii() and resume_from.isdigit() and len(resume_from) <= 18
                     else 0)

    async def event_generator():
        event_id = last_event_id
        last_progress = -1
        last_step = ""
        heartbeat_interval = 15
        last_heartbeat = time.time()

        while True:
            if await request.is_disconnected():
                return

            job = await store.get_job(job_id)
            if job is None:
                # Gone from memory: saved and finished, most of the time, in
                # the half second since the last look. The saved row carries
                # the end the stream was opened to wait for.
                job = await _finished_job(job_id)
            if job is None:
                event_id += 1
                yield format_sse_event(event_id, "expired", {"status": "expired"})
                return

            progress = job.get("progress", 0)
            step = job.get("step", "")
            status = job.get("status", "queued")

            if progress != last_progress or step != last_step:
                event_id += 1
                event_data = {
                    "status": status,
                    "progress": progress,
                    "step": step,
                }
                event_type = "progress"
                if status == "completed":
                    event_type = "complete"
                    event_data["meta"] = _public_meta(job.get("meta"))
                    event_data["results"] = job.get("results")
                elif status == "failed":
                    event_type = "error"
                    # The failure code (see classify_failure), never the
                    # exception text behind it.
                    event_data["error"] = (job.get("meta") or {}).get("error")

                yield format_sse_event(event_id, event_type, event_data)
                last_progress = progress
                last_step = step
                last_heartbeat = time.time()

            if status in ("completed", "failed"):
                return

            now = time.time()
            if now - last_heartbeat >= heartbeat_interval:
                yield ": heartbeat\n\n"
                last_heartbeat = now

            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import unquote

from typing import Literal

import idna
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# These patterns end on \Z and are applied with fullmatch, and their digits
# are written [0-9]. "$" also matches just before a trailing newline, and "\d"
# takes any Unicode digit: "20200101000000\n" and fourteen full-width digits
# both passed as a timestamp, and "example.com\n" as a domain.
DOMAIN_RE = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?\.)+"
    # A letters-only extension, or a punycode one (.xn--p1ai is .рф).
    r"(?:[a-zA-Z]{2,63}|xn--[a-zA-Z0-9\-]{1,59})\Z"
)

IP_RE = re.compile(r"^[0-9]{1,3}(?:\.[0-9]{1,3}){3}\Z")

TIMESTAMP_RE = re.compile(r"^[0-9]{14}\Z")
WAYBACK_URL_RE = re.compile(r"^https?://[^\s]{3,2048}\Z")
DATE_MONTH_RE = re.compile(r"^[0-9]{4}-(?:0[1-9]|1[0-2])\Z")


def _has_dot_dot_segment(url: str) -> bool:
    """True when a path segment of `url` is "..", plain or percent-encoded.

    A snapshot URL is appended to https://web.archive.org/web/<timestamp>/ and
    the HTTP client resolves dot segments over the whole path before sending:
    enough of them and the request goes to another archive.org endpoint than
    the capture. The scraper refuses such a page when its turn comes
    (escapes_archived_site); a request that lists one is refused here, before
    anything is queued. Stricter than the scraper on purpose: a ".." that
    stays inside the site is not requested as written either, so nothing
    worth scanning is lost. The query string is left alone, the client does
    not resolve it."""
    head = re.split(r"[?#]", url, maxsplit=1)[0]
    for _ in range(4):
        decoded = unquote(head)
        if decoded == head:
            break
        head = decoded
    else:
        return True   # still encoded after four rounds: not written by accident
    return ".." in re.split(r"[/\\]", head)


def _normalize_domain(v: str) -> str:
    v = v.strip().lower()
    if len(v) > 255:
        raise ValueError("Domain too long (max 255 characters)")
    # People paste full URLs straight from the address bar; accept them and
    # keep only the host (scheme, credentials, port, path, query all dropped).
    v = re.sub(r"^[a-z][a-z0-9+.-]*://", "", v)
    v = v.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    v = v.rsplit("@", 1)[-1].split(":", 1)[0]
    v = v.removeprefix("www.").rstrip(".")
    # An internationalised name (café.fr, пример.рф) is archived under its
    # punycode form, which is what the archive index is queried with.
    if not v.isascii():
        try:
            v = idna.encode(v, uts46=True).decode("ascii")
        except (idna.IDNAError, UnicodeError):
            raise ValueError(f"Invalid domain format: {v}") from None
    if IP_RE.fullmatch(v):
        raise ValueError("IP addresses are not supported, use a domain name")
    if not DOMAIN_RE.fullmatch(v):
        raise ValueError(f"Invalid domain format: {v}")
    return v


def snapshot_url_problem(url: str) -> str | None:
    """Why a scan request would refuse `url` as a snapshot, or None.

    The scraper embeds this URL into a Wayback fetch; requiring a plain
    http(s) scheme blocks the obvious SSRF-adjacent attempts (javascript:,
    data:, file:, ftp: that the user could try). The preflight drops the
    captures this refuses, so the scope picker never offers one: a single
    archived URL of 2049 characters used to make the whole scan fail.
    """
    if not WAYBACK_URL_RE.fullmatch(url):
        return "url must be a plain http(s) URL"
    if _has_dot_dot_segment(url):
        return "url must not contain a '..' path segment"
    return None


class SnapshotRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: str
    url: str

    @field_validator("timestamp")
    @classmethod
    def _ts_format(cls, v: str) -> str:
        if not TIMESTAMP_RE.fullmatch(v):
            raise ValueError("timestamp must be 14 digits (YYYYMMDDhhmmss)")
        return v

    @field_validator("url")
    @classmethod
    def _url_format(cls, v: str) -> str:
        problem = snapshot_url_problem(v)
        if problem:
            raise ValueError(problem)
        return v


class SnapshotDetail(BaseModel):
    timestamp: str
    url: str
    digest: str | None = None
    # Number of its content among those of the domain: captures that share it
    # are one page to download (services/same_content.py). None: not known.
    content: int | None = None


class PathGroup(BaseModel):
    path: str
    score: int  # 1=low, 2=homepage, 3=high
    count: int
    first: str  # YYYYMMDDhhmmss
    last: str
    snapshots: list[SnapshotDetail]


class ScanConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cap: int | None = None
    date_from: str | None = None
    date_to: str | None = None
    # 'max' is the completeness-first preset: skip dedup, raise caps,
    # and do per-path coverage instead of budget allocation. Use when
    # you're investigating an incident and would rather pay wall-time
    # than miss a snapshot. 'quick' stops at 500 pages; 'standard' takes 50
    # captures a year at most, as the interface's Standard does; 'full' every
    # distinct capture; each up to the instance ceiling (services/filters.py).
    # The interface sends the captures it picked.
    depth: Literal["quick", "standard", "full", "max"] = "standard"
    categories: list[str] | None = None
    smart_dedup: bool = True
    # Drop any snapshot whose URL contains one of these substrings (case-
    # insensitive), e.g. ["blog", "tag", "author"] to skip a noisy blog. The
    # interactive picker applies this client-side too; this covers the fallback
    # crawl path (huge domains where preflight is skipped).
    exclude_keywords: list[str] | None = None
    # Which archive the scan reads: the Wayback Machine (the default, and the
    # only choice the scan routes accept unless COMMONCRAWL_ENABLED is set),
    # Common Crawl alone, or both merged into one report (services/sources.py).
    # Kept here so it travels with the job through the queue and a restart.
    source: Literal["wayback", "commoncrawl", "both"] = "wayback"
    # Read the scripts, robots.txt and sitemaps of the site too. They take the
    # place of some pages and are never added to them, so the scan asks the
    # archive for no more than without it (services/site_files.py).
    site_files: bool = False

    @field_validator("exclude_keywords")
    @classmethod
    def _clean_keywords(cls, v: list[str] | None) -> list[str] | None:
        if not v:
            return None
        cleaned: list[str] = []
        for kw in v:
            kw = (kw or "").strip().lower()
            if kw and len(kw) <= 64 and kw not in cleaned:
                cleaned.append(kw)
            if len(cleaned) >= 50:
                break
        return cleaned or None

    @field_validator("date_from", "date_to")
    @classmethod
    def _date_month(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not DATE_MONTH_RE.fullmatch(v):
            raise ValueError("date must be YYYY-MM")
        return v

    @field_validator("cap")
    @classmethod
    def cap_bounds(cls, v: int | None) -> int | None:
        if v is not None and v < 1:
            raise ValueError("cap must be >= 1")
        return v

    @model_validator(mode="after")
    def _date_order(self) -> "ScanConfig":
        # An inverted range kept no capture, and the scan ended "completed"
        # and empty, read as nothing archived.
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("the date range ends before it starts")
        return self


class DateRange(BaseModel):
    first: str | None = None
    last: str | None = None


class SubdomainGroup(BaseModel):
    subdomain: str
    snapshot_count: int
    first: str | None = None
    last: str | None = None


class PreflightResponse(BaseModel):
    domain: str
    total_snapshots: int
    html_snapshots: int
    unique_paths: int
    unique_content: int
    date_range: DateRange
    suggested_config: ScanConfig
    path_groups: list[PathGroup] = []
    subdomain_groups: list[SubdomainGroup] = []
    # What each archive holds for the domain, when the preflight was asked
    # for another source than the Wayback Machine alone; None otherwise.
    # {"wayback": {...}, "commoncrawl": {...}}: see docs/API.md.
    sources: dict[str, Any] | None = None


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain: str
    config: ScanConfig | None = None
    # Upper bound on selected_snapshots keeps a malicious client from
    # forcing a 5-million-item in-memory allocation in the pipeline.
    selected_snapshots: list[SnapshotRef] | None = Field(default=None, max_length=5000)
    # Guardrail bypass: by default, if a recent completed scan already exists for
    # this domain, the server returns it instead of re-scanning (avoids hammering
    # archive.org for a domain we already have). "Scan more" sets force=True to
    # deliberately run a fresh, denser scan.
    force: bool = False

    @field_validator("domain", mode="before")
    @classmethod
    def normalize_domain(cls, v: str) -> str:
        return _normalize_domain(v)


class ScanCreateResponse(BaseModel):
    """v2 scan submission response, public-facing url_id + queue info."""
    job_id: str
    url_id: str
    url: str
    status: str
    position: int
    eta_seconds: int
    # True when an existing recent scan for this domain was returned instead of
    # launching a new one (the guardrail against re-scanning the same domain).
    reused: bool = False
    # True when `reused` points at a scan still queued/running: the caller is
    # attached to it and watches the same live progress.
    live: bool = False
    # How long scans are kept; lets the UI explain why a reused scan opens
    # instantly instead of re-scanning.
    retention_days: int | None = None
    # True when the reused report was read by an earlier version of the
    # extractors (its meta.extractor is not the current one): a new scan, with
    # force, reads the pages again with this one.
    older_reading: bool = False


class JobStatus(BaseModel):
    id: str
    domain: str
    status: str
    progress: int
    step: str
    created_at: datetime
    updated_at: datetime
    meta: dict[str, Any] | None = None
    results: dict[str, Any] | None = None
    url_id: str | None = None
    position: int | None = None
    eta_seconds: int | None = None
    total_in_queue: int | None = None
    # A queued scan held back by a pause of archive.org: {"seconds", "by"}
    # (services/background_tasks.held_for).
    held: dict[str, Any] | None = None


class HealthResponse(BaseModel):
    status: str
    active_jobs: int
    uptime_seconds: float
    version: str
    # Short hash of the commit this image was built from, and when it was built.
    # Baked in at build time (Dockerfile ARG), so "what is running" is a question
    # with an answer instead of a file-by-file comparison. Empty on a source run.
    commit: str = ""
    built_at: str = ""
    # services/identity.fingerprint of this instance: the command line reads
    # it to tell a server working in its own database (one that does not take
    # turns with it, in a container most likely) from one sharing its own.
    instance: str = ""


class StatsResponse(BaseModel):
    total_scans_run: int
    active_jobs: int



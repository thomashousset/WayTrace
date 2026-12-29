#!/usr/bin/env python3
"""Offline screenshots of every screen of the WayTrace interface.

    <venv python> tools/capture/capture.py --out <dir> [--only <pattern>]
        [--theme dark|light|both] [--viewport desktop|mobile|tablet|wide|all]
        [--lang en|fr] [--compare <other dir>]

Starts the real application on loopback against a synthetic archive
(offline.py, synthetic.py), walks the catalogue below with a headless Firefox,
and writes one PNG per screen, theme and size, plus an index.html to review
them. Nothing reaches the network: see README.md for how that is enforced.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import hashlib
import html
import json
import os
import shutil
import signal
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlencode

# ---------------------------------------------------------------------------
# The catalogue
# ---------------------------------------------------------------------------
# One entry per screen. This is the part to edit when the interface changes:
# a new page gets a line, a renamed element gets its selector updated.

VIEWPORTS = {
    "desktop": (1440, 900),
    "wide": (1920, 1080),
    "tablet": (820, 1180),
    "mobile": (390, 844),
}
EVERY = ("desktop", "wide", "tablet", "mobile")
BOTH = ("desktop", "mobile")
# Sizes rendered as a touch device (no hover, coarse pointer): what the
# interface's own media queries look at to tell a phone from a narrow window.
TOUCH = ("tablet", "mobile")


@dataclass(frozen=True)
class Screen:
    name: str               # stable: file names and --only are built on it
    route: str              # what follows "#"; {report}, {running}... become the id of that seeded scan
    state: str = "seeded"   # what the instance holds when the picture is taken (offline.STATES)
    sizes: tuple = BOTH
    do: tuple = ()          # what a person does first (driver.js lists the steps)
    storage: tuple = ()     # localStorage entries, "key:value"
    scroll: str = ""        # where the window is scrolled to: a selector, "selector@offset", or pixels
    full: bool = False      # also the whole page, when it is longer than the window
    expect: str = ""        # a selector that must be on screen, or the capture is reported as failed
    note: str = ""          # shown in the index


# Loading placeholders. One still on screen means the picture was taken too early.
LOADING_MARKERS = (".skel",)

_ACME = "acme-industries.example"

# A list of watched terms as the browser keeps it (frontend/terms.js), in two cases.
_WATCHED = "wt_terms:" + json.dumps({"v": 1, "groups": [
    {"name": "Forges 2012", "on": True, "terms": ["Pierre Lefebvre", "+33 1 99 00 12 34", "meridian-outillage.example", "UA-3812345-9", "Nadia Benali"]},
    {"name": "", "on": True, "terms": ["WordPress", "p.lefebvre@" + _ACME, "10.12.4.17", "nobody@nowhere.example"]}],
    "searches": [{"name": "Leaks before 2012", "q": "level:leak before:2012"}, {"name": "People, not the press", "q": "cat:email,persons -presse"}]}, separators=(",", ":"))

SCREENS = (
    # -- first run, and an instance that has not scanned anything yet --------
    Screen("01-setup-wizard", "/setup", state="fresh", sizes=EVERY, full=True,
           expect="#view-setup.active #setup-contact",
           note="First-run wizard, shown until it is completed or skipped."),
    Screen("02-home-no-scan-yet", "/", state="empty", expect="#view-home.active #home-strata .strata",
           note="Home page of an instance that has never scanned: the example of a report."),
    Screen("03-history-empty", "/history", state="empty", expect="#view-history.active #my-scans",
           note="My scans, with nothing to list."),

    # -- home ---------------------------------------------------------------
    Screen("04-home", "/", sizes=EVERY, expect="#view-home.active #home-scans .home-scan",
           note="Home page of an instance that has scanned: its scans under the field, no example."),
    Screen("05-home-not-a-website", "/", expect="#home-guide",
           do=("fill:.home-search-input=gmail.com", "click:.home-search-btn"),
           note="A mail provider typed into the search box: the guidance shown instead of a scan."),
    Screen("06-home-email-typed", "/", expect="#home-guide",
           do=("fill:.home-search-input=j.martin@" + _ACME, "click:.home-search-btn"),
           note="An email address typed into the search box."),
    Screen("07-home-scans-in-flight", "/", state="live", expect="#view-home.active #home-status-line .hs-dot",
           note="Status line while one scan runs and two wait."),

    Screen("09-bar-search", "/changelog", sizes=("mobile",), do=("click:#nav-find",), expect=".navbar.is-finding .nav-input",
           note="On a phone, the domain field put over the bar by its button."),

    # -- scope (preflight) --------------------------------------------------
    Screen("10-scope-default", "/scope/" + _ACME, sizes=EVERY, full=True,
           expect='#scope-adv #scope-custom-toggle[aria-expanded="false"]',
           note="Scope step as it opens: the recommended selection, details folded."),
    Screen("11-scope-custom", "/scope/" + _ACME, sizes=EVERY, full=True,
           storage=("wt_scope_custom:1",), expect='#scope-adv #scope-custom-toggle[aria-expanded="true"]',
           note="Scope step with the custom settings open (subdomains, pages, dates, density, categories)."),
    Screen("15-scope-period-chosen", "/scope/" + _ACME, do=("click:#scope-histogram .yr[data-y='2012']",),
           expect="#scope-histogram .yr.is-out", note="One year taken on the bars of the scope page: the others step back, every count follows."),
    Screen("12-scope-nothing-archived", "/scope/never-archived.example", expect="#scope-empty",
           note="A domain the archive holds nothing for."),
    Screen("13-scope-archive-refuses", "/scope/walled-garden.example", expect="#scope-empty",
           note="A domain whose index the archive refuses to serve."),
    Screen("14-scope-index-unavailable", "/scope/slow-index.example", expect="#scope-adv",
           note="The index did not answer: the fallback offered instead of the pickers."),

    # -- a scan that is not finished ----------------------------------------
    Screen("20-scan-queued", "/s/{queued}", state="live", sizes=EVERY, expect=".pub-state-num"),
    Screen("29-scan-queued-held", "/s/{queued}", state="held", sizes=EVERY, expect=".pub-held:not([hidden]) .pub-held-say",
           note="A scan waiting while archive.org has asked for a pause: until when at the earliest, and who asked."),
    Screen("27-scan-starting", "/s/{starting}", state="starting", expect=".pub-run-live .run-fig.is-bare",
           note="The pages are chosen and none has been read: the ground the site will be drawn on."),
    Screen("21-scan-running", "/s/{running}", state="live", sizes=EVERY, expect=".pub-run-live .live-t .live-row",
           note="Download phase, 132 of 400 pages, with the findings extracted so far."),
    Screen("22-scan-running-stop-asked", "/s/{running}", state="live",
           do=("click:.pub-stop-btn",), expect=".pub-stop-yes",
           note="The stop button once pressed: the confirmation asked in place."),
    Screen("28-scan-running-values", "/s/{running}", state="live", scroll=".pub-live@72", expect=".pub-live .live-row",
           note="Further down the same page: what has been found so far, a line per category."),
    Screen("23-scan-failed", "/s/{failed}", sizes=EVERY, expect=".pub-end",
           note="A scan whose index request timed out."),
    Screen("24-scan-failed-refused", "/s/{refused}", expect=".pub-end",
           note="A scan the archive refused: no retry offered."),
    Screen("25-scan-expired", "/s/{expired}", expect=".pub-end"),
    Screen("26-scan-not-found", "/s/{missing}", expect=".pub-end"),

    # -- the report ---------------------------------------------------------
    Screen("30-report", "/s/{report}", sizes=EVERY, full=True, expect="#view-results.active #r2-main .r2-catblock",
           note="Top of a rich report: summary, query bar, rail by tier, and the table of every finding."),
    Screen("31-report-presence-latest", "/s/{report}?p=live", sizes=("desktop",), expect="#r2-rail [data-fk='pres:live'].on",
           note="State filter: values still there at the last capture. Beside the table on a wide screen only."),
    Screen("32-report-presence-gone", "/s/{report}?p=gone", sizes=("desktop",), expect="#r2-rail [data-fk='pres:gone'].on",
           note="State filter: values not seen again, with no proof of removal (undetermined)."),
    Screen("33-report-presence-removed", "/s/{report}?p=removed", sizes=("desktop",), expect="#r2-rail [data-fk='pres:removed'].on",
           note="State filter: values the site took down."),
    Screen("34-report-leak-category", "/s/{report}?cat=api_keys", sizes=EVERY, scroll="#r2-main@76",
           expect="#r2-main .r2-catblock .r2-row", note="A leak category open: API keys."),
    Screen("35-report-large-category", "/s/{report}?cat=assets", scroll="#r2-main@76",
           expect="#r2-main .r2-catblock .r2-row", note="A category of more than 450 rows."),
    Screen("36-report-show-more", "/s/{report}?cat=assets", scroll=".r2-more@520", expect=".r2-more .r2-morebtn",
           note="End of the first 200 rows of that category: the show-more bar."),
    Screen("74-report-timeline-compare", "/s/{report}?view=activity&cmp=api_keys,endpoints,emails,assets",
           scroll=".r2-tlsec-cmp@96", expect="#r2-main .r2-tlsec-cmp .r2-lane-cmp",
           note="Four categories ticked in the timeline, side by side."),
    Screen("73-report-outgoing-domains", "/s/{report}?cat=outgoing_links&out=domains", scroll="#r2-main@76",
           expect="#r2-main .r2-domtable .r2-domrow", note="Outgoing links grouped by site, opened from its line of the rail."),
    Screen("37-report-filter", "/s/{report}?q=staging", scroll="#r2-summary@76", expect="#r2-main .r2-row",
           note="Text filter with matches."),
    Screen("38-report-filter-no-match", "/s/{report}?q=zzz-no-such-value", scroll="#r2-summary@76",
           expect="#view-results.active #r2-main", note="Text filter with no match."),
    Screen("39-report-activity", "/s/{report}?view=activity", sizes=EVERY, full=True,
           expect="#r2-vbtn-activity.active", note="Timeline: first seen, removed and page gone per year, categories year by year, followed values, favicons, log."),
    Screen("77-report-timeline-log", "/s/{report}?view=activity", do=("click:#tl-log .tl-evrow.is-gone .tl-evbtn",),
           scroll="#tl-log .tl-evrow.is-unfolded@320", expect="#tl-log .tl-evvals .r2-row",
           note="The log of the timeline, a line an event: the values one capture showed last and one capture proved gone, or showed first. The latest page gone is open on its values."),
    Screen("40-report-sparse", "/s/{sparse}", sizes=EVERY, expect="#view-results.active #r2-main",
           note="A report with a handful of findings."),
    Screen("41-report-empty", "/s/{nopage}", expect="#view-results.active",
           note="A finished scan that found no page to read: zero findings."),
    Screen("42-report-export-menu", "/s/{report}", do=("click:#v2-download-btn",),
           expect="#export-drawer.open #exp-picks input:checked", note="Export: the findings it takes and the case file, then every format, in four groups."),
    Screen("43-report-shortcuts", "/s/{report}", sizes=("desktop",), do=("click:#r2-display > summary", "click:#r2-display .r2-kbhint"),
           expect="#kb-overlay.visible"),
    Screen("44-report-page-search", "/s/{report}", scroll="#pagesearch-results@140",
           do=("click:#r2-vbtn-text", "fill:#r2-filter=backoffice", "click:#pagesearch-results .ps-open"),
           expect="#pagesearch-results mark", note="Search in the text of the archived pages, an address opened on its captures."),
    Screen("45-report-favicons", "/s/{report}?cat=favicons", scroll="#r2-main@76", expect="#r2-main .r2-catblock",
           note="Favicon category."),
    Screen("47-report-detail", "/s/{report}?cat=api_keys", sizes=EVERY, scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-val",
           note="The detail of a finding: the value, Copy proof first, its sorting, then its facts, its captures and what it shares."),
    Screen("158-report-detail-proof", "/s/{report}?cat=emails&p=removed", scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open", "focus:#finding-drawer .fd-cite"), expect="#finding-drawer.open .fd-cite",
           note="The detail of an address removed, and the button that copies its proof, first under the value: the value, its dates, its state, its captures."),
    Screen("48-report-selection", "/s/{report}?cat=emails", scroll="#r2-main@76",
           do=("click:#r2-main .r2-selall",), expect="#r2-selbar:not([hidden])",
           note="Every value of a category ticked: the selection bar."),
    Screen("49-report-highlights", "/s/{report}?view=marks", expect="#r2-main .mk .mk-go",
           note="Every highlight of the report, one line each."),
    Screen("75-report-grouped-by-page", "/s/{report}?g=page&tier=LEAK", expect="#r2-main .r2-grow",
           note="The leaks gathered by the archived page that first showed them."),
    Screen("76-report-query", "/s/{report}?q=host%3Astaging%20-cat%3Aassets", expect="#r2-main .r2-row",
           note="A query with fields: what one host showed, but its files."),
    Screen("81-report-grouped-by-identifier", "/s/{report}?g=id", sizes=EVERY, expect="#r2-main .r2-grow",
           note="The identifiers that findings of different kinds share: what nobody asked for."),
    Screen("82-report-form-fields", "/s/{report}?cat=hidden_fields&g=f:form_action", sizes=BOTH, expect="#r2-main .r2-grow",
           note="Hidden fields gathered by the form they were sent to, any noted field being a group."),
    Screen("83-report-category-column", "/s/{report}?cat=meta_info", sizes=BOTH, expect="#r2-main td.c-note",
           note="A category open: the column that tells its rows apart, here the property of the meta tag."),
    Screen("99-report-internal-hosts", "/s/{report}?cat=internal_hosts", sizes=BOTH, expect="#r2-main td.c-note",
           note="The names of machines of the internal network, with where each was read."),
    Screen("84-report-case-file", "/s/{report}?cat=api_keys", sizes=BOTH, scroll="#r2-main@76",
           do=("click:#r2-main .r2-row:nth-child(3) .r2-open", "click:[data-fk='case:aside']", "click:#r2-main .r2-row:nth-child(2) .r2-open", "click:[data-fk='case:check']",
               "click:#r2-main .r2-row:nth-child(1) .r2-open", "click:[data-fk='case:kept']", "click:[data-fk='case:note']", "fill:#fd-case-n=Same account as the 2012 dump. Ask the client."),
           expect="#fd-case-n", note="Three findings sorted in the case file, one with a note: the detail, the rows and the rail."),
    Screen("85-report-case-export", "/s/{report}?cat=api_keys", do=("click:#r2-main .r2-row:nth-child(1) .r2-open", "click:[data-fk='case:kept']", "click:#v2-download-btn"),
           expect="#export-drawer.open #exp-case-row:not([hidden])", note="Export once there is a case file: one box under the findings takes it, whatever the format."),
    Screen("98-report-export-case-report", "/s/{report}?cat=api_keys", sizes=EVERY,
           do=("click:#r2-main .r2-row:nth-child(2) .r2-open", "click:[data-fk='case:kept']", "click:#r2-main .r2-row:nth-child(1) .r2-open", "click:[data-fk='case:kept']", "click:[data-fk='case:note']",
               "fill:#fd-case-n=Same account as the 2012 dump. Ask the client.", "press:#fd-case-n=Tab", "click:#finding-drawer .tl-close-btn", "click:#v2-download-btn", "click:#exp-picks input[value=kept]"),
           expect="#export-drawer.open #exp-case-row:not([hidden])", note="The written report of the kept findings: which findings and the case file, then the formats, the marking and who signs under the one chosen."),
    Screen("106-report-export-stix", "/s/{report}?cat=api_keys", sizes=BOTH,
           do=("click:#r2-main .r2-row:nth-child(2) .r2-open", "click:[data-fk='case:kept']", "click:#r2-main .r2-row:nth-child(1) .r2-open", "click:[data-fk='case:kept']", "click:[data-fk='case:note']",
               "fill:#fd-case-n=Same account as the 2012 dump. Ask the client.", "press:#fd-case-n=Tab", "click:#finding-drawer .tl-close-btn", "click:#v2-download-btn", "click:#exp-picks input[value=kept]", "click:#exp-format-group input[value=stix]"),
           expect="#export-drawer.open #exp-say:not([hidden])", note="The same for STIX 2.1: what becomes an observation, what becomes a note, and that no indicator is made."),
    Screen("107-report-export-misp", "/s/{report}?cat=api_keys", sizes=BOTH, do=("click:#r2-main .r2-selall", "click:#r2-selbar button[onclick='openExportDrawer()']", "click:#exp-format-group input[value=misp]"),
           expect="#export-drawer.open #exp-say:not([hidden])", note="Opened from the selection, for MISP: under it, what it makes and its marking; no organisation to give, the event is that of whoever imports it."),
    Screen("86-report-display-menu", "/s/{report}", sizes=BOTH, do=("click:#r2-display > summary",), expect="#r2-display[open] .dsp input:checked",
           note="The display menu: kind of list, columns, text, strata, filters, detail."),
    Screen("87-report-display-compact", "/s/{report}", sizes=EVERY, storage=('wt_display:{"view":"compact"}',), scroll="#r2-main@76", expect='[data-view="compact"] #r2-main .r2-row',
           note="The compact list: one line per value."),
    Screen("88-report-display-list", "/s/{report}?cat=html_comments", sizes=BOTH, storage=('wt_display:{"view":"list"}',), scroll="#r2-main@76", expect='[data-view="list"] #r2-main .r2-row',
           note="The list: each value in full across, what qualifies it on a line under it."),
    Screen("89-report-display-values", "/s/{report}?cat=linked_documents&g=ext", sizes=BOTH, storage=('wt_display:{"view":"values"}',), scroll="#r2-main@76", expect='[data-view="values"] #r2-main .r2-row',
           note="The values alone, one per line, gathered by extension."),
    Screen("90-report-display-own", "/s/{report}?tier=LEAK", storage=('wt_display:{"cols":["cat","last","page"],"text":"large","strata":"small","rail":"off","detail":"bottom"}',),
           do=("click:#r2-main .r2-row:nth-child(2) .r2-open",), expect="#finding-drawer.open .fd-val",
           note="Other choices: three columns, large text, reduced strata, filters behind a button, the detail at the bottom."),
    Screen("108-report-found-in-a-field", "/s/{report}?q=form_action%3Aformmail%7Ccheckout%20proprety%3Ax", expect="#r2-main .r2-why",
           note="Rows found by a field noted beside the value, and a field nothing has."),
    Screen("79-report-detail-identifiers", "/s/{report}?q=val%3A%3D10.12.4.17", sizes=EVERY, scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-gs table:not([hidden]) tr",
           note="The detail of an internal address: its captures, the same address elsewhere, its network, and no service to look it up outside."),
    Screen("80-report-detail-outside", "/s/{report}?q=val%3A%3Dstaging.acme-industries.example%20cat%3Asubdomains", sizes=BOTH, scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open", "focus:#fd-body .fd-out tr:nth-child(4) a"), expect="#finding-drawer.open .fd-out tbody tr",
           note="The detail of a subdomain: where to look it up, and what each service learns."),
    Screen("78-report-syntax", "/s/{report}", sizes=BOTH, do=("click:#r2-qmenu > summary",), expect="#r2-qmenu[open] .r2-qfs button",
           note="The syntax of the search, and every field noted in this report."),
    Screen("57-report-category-sheet", "/s/{report}", sizes=("mobile",), do=("click:#r2-catbtn",),
           expect="#r2-rail.is-open", note="On a phone, the categories as a sheet over the report."),
    Screen("57a-report-rail-folds", "/s/{report}", sizes=("mobile",), do=("click:#r2-catbtn", "click:#r2-rail [data-fk='rail-heavy']"),
           expect="#r2-rail.is-open [data-fk='rail-heavy'][aria-expanded='true']", note="The end of the sheet: the routes, the meta tags and the static files of the background, folded, opened."),
    Screen("57b-report-rail-end", "/s/{report}", sizes=("desktop",), do=("click:#r2-rail [data-fk='rail-heavy']",), scroll="#r2-main@76",
           expect="#r2-rail [data-fk='rail-heavy'][aria-expanded='true']", note="The end of the rail: the routes, the meta tags and the static files of the background, folded, opened."),
    Screen("58-report-urls", "/s/{report}?view=urls", sizes=EVERY, full=True,
           expect="#r2-vbtn-urls.active", note="URL inventory: counts by state and kind, captures per year, the addresses and their answers."),
    Screen("59-report-urls-removed", "/s/{report}?view=urls&us=removed", do=("click:#r2-main .u-proofbtn",),
           scroll="#r2-main .u-row.is-open@170",
           expect="#r2-main .u-proofrow", note="Removed addresses, one opened on its proof: the last 200 and the capture that shows it gone."),
    Screen("60-report-urls-none", "/s/{nourls}?view=urls", scroll="#r2-main@76", expect="#r2-main .r2-noresults",
           note="A scan without an inventory: why, in the words of meta.urls.reason."),
    Screen("61-report-export-urls", "/s/{report}?view=urls&uk=document", do=("click:#v2-download-btn", "click:#exp-format-group input[value=urlscsv]"),
           expect="#export-drawer.open #exp-format-group input[value=urlscsv]:checked", note="Export from the inventory: the addresses in a group of their own, with the filters in force, and no finding taken."),
    Screen("100-report-page-changes", "/s/{report}?view=changes", sizes=EVERY, full=True, expect="#r2-main .ph-dt .ph-row",
           note="The pages whose text changed between two captures, those that changed most first."),
    Screen("101-report-page-captures", "/s/{report}?view=changes&page=acme-industries.example%2Fteam", sizes=EVERY, full=True,
           expect="#r2-main .ph-caps .ph-q", note="The captures of one page, oldest first: what each removed and added, the ones in between folded."),
    Screen("102-report-page-compared", "/s/{report}?view=changes&page=acme-industries.example%2Fteam&va=20111115022050&vb=20141009195018",
           sizes=EVERY, full=True, scroll="#r2-main@110", expect="#ph-diff .ph-l.is-del",
           note="Two captures of the team page line by line, with the findings that went and came."),
    Screen("103-report-page-next-change", "/s/{report}?view=changes&page=acme-industries.example%2Fcontact&va=20151219154530&vb=20170215205153",
           do=("click:[data-fk='phnext']", "press:j"), scroll="#ph-diff .is-at@300", expect="#ph-diff .ph-ch.is-at",
           note="The second change of a comparison, reached with the button then the keyboard; a date set aside."),
    Screen("104-report-page-not-kept", "/s/{report}?view=changes&page=acme-industries.example&va=20041226230825&vb=20050108164559", scroll="#r2-main@110",
           expect="#ph-diff .u-note", note="A capture whose text was not kept: nothing is said of what was removed."),
    Screen("105-report-detail-its-page", "/s/{report}?cat=persons&p=removed", scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-dl a[href*='view=changes']",
           note="The detail of a name removed: a link to what changed on its page when it went."),
    Screen("110-report-cards", "/s/{report}?view=cards", sizes=EVERY, full=True, expect="#r2-main .cd-all .cd-row",
           note="The cards of the report: people, organisations, infrastructure, with what else is on each."),
    Screen("111-report-cards-to-compare", "/s/{report}?view=cards&ct=like", sizes=EVERY, expect="#r2-main .cd-pairs .cd-row",
           note="The names that look alike, for the reader to put together or not."),
    Screen("112-report-card", "/s/{report}?view=cards&ct=person&q=grant", sizes=EVERY, full=True, do=("click:#r2-main .cd-name",), expect="#r2-main .cd-mem .cd-row",
           note="The card of a person: why each finding is on it, the names alike, the linked cards, the pages."),
    Screen("113-report-card-organisation", "/s/{report}?view=cards&ct=org", full=True, do=("click:#r2-main .cd-name",), expect="#r2-main .cd-rel .cd-row",
           note="The card of the company: its shared mailboxes, the accounts of the same name, its people."),
    Screen("62-report-compare-menu", "/s/{report}", do=("click:#v2-compare-btn",),
           expect="#v2-compare-menu[open] .wt-menu-pop a", note="Compare with…: the other scans of the domain."),
    Screen("70-report-new-leaks", "/s/{report}?tier=LEAK", sizes=EVERY, scroll="#r2-main@76", expect="#r2-main .r2-row",
           note="The leak tier: server code served as text, a login in a URL (its password masked), an error page, server paths, links to secret files."),
    Screen("71-report-source-code-detail", "/s/{report}?cat=source_code_leaks", sizes=BOTH, scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-val",
           note="The detail of a block of server code served unprocessed."),
    Screen("72-report-url-credentials", "/s/{report}?cat=url_credentials", sizes=BOTH, scroll="#r2-main@76",
           expect="#r2-main .r2-row", note="A login written in a URL: the password is masked."),
    Screen("63-compare", "/compare/{report}/{report2}", sizes=EVERY, full=True, expect="#view-compare.active .cmp-scans",
           note="Two scans compared: pages read by each, findings and addresses that differ, and why a value is absent."),

    # -- the sample report, on an instance without a scan ----------------------
    Screen("120-sample", "/s/demo", state="empty", sizes=EVERY, expect="#res-meta .demo-note",
           note="The sample report every instance ships: said to be invented under the name of the site."),
    Screen("121-sample-detail", "/s/demo?q=id%3A%3D10.12.4.17", state="empty", scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-acts .fd-cite",
           note="A finding of the sample: Copy proof first, the sorting, its captures, and no link to an archive."),
    Screen("122-sample-changes", "/s/demo?view=changes&page=acme-industries.example%2Fteam", state="empty",
           expect="#r2-main .ph-caps .ph-q", note="The history of a page of the sample."),
    Screen("123-sample-compared", "/compare/demo/demo-2022", state="empty", expect="#view-compare.active .cmp-scans",
           note="The two scans of the sample, three years apart."),
    Screen("125-states-explained", "/s/demo?p=unread", state="empty", sizes=("desktop",), do=("click:.r2-means > summary",),
           expect=".r2-means[open] dd", note="What the states mean, in the rail and over the list of the one chosen."),
    Screen("126-nothing-left", "/s/demo?q=cat%3Aapi_keys%20host%3Astaging&p=removed", state="empty", scroll="#r2-query",
           expect="#r2-main .r2-loosen li", note="Several filters that leave nothing: what each one hides."),
    Screen("127-page-text", "/s/demo?view=text", state="empty", expect="#pagesearch-results .ps-say",
           note="The search in the text of the pages, before a word is typed."),
    Screen("128-searches", "/s/demo", state="empty", do=("click:#r2-qmenu > summary",), expect="#r2-qhelp tr",
           note="The Searches menu opens on searches made from the report."),

    # -- what the scans have in common ----------------------------------------
    Screen("91-report-across-scans", "/s/{report}?q=scan%3A*", state="related", sizes=EVERY, expect="#r2-main .r2-across",
           note="The values two other scans have too: beside each value where, and in the rail a line per domain."),
    Screen("92-report-across-detail", "/s/{report}?q=val%3A%3Dp.lefebvre@" + _ACME + "&in=emails", state="related", sizes=EVERY, scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-across tbody tr",
           note="The detail of an address found on another site: its period and its state there, and the way to that report."),
    Screen("93-report-across-groups", "/s/{report}?g=scan&q=scan%3A*", state="related", expect="#r2-main .r2-grow",
           note="The same values gathered by the domain that has them too."),
    Screen("94-report-opened-on-a-value", "/s/{sister}?at=french_business_ids.0", state="related", expect="#finding-drawer.open .fd-across tbody tr",
           note="Where the link of the detail leads: the other report, on that value."),
    Screen("95-history-value-search", "/history", state="related", sizes=EVERY, do=("fill:#ms-q=lefebvre",), expect="#ms-found .find-row",
           note="A value looked for in every scan, from the page that lists them."),
    Screen("96-history-value-and-domain", "/history", state="related", do=("fill:#ms-q=acme",), expect="#ms-found .find-row",
           note="A text that is in a domain and in values: the scans, then the values."),
    Screen("97-history-value-not-found", "/history", state="related", do=("fill:#ms-q=nobody@nowhere.example",), expect="#ms-found .find-note",
           note="A value no scan has: what was searched is said."),

    # -- the watched terms ------------------------------------------------------
    Screen("130-terms-empty", "/terms", sizes=EVERY, expect="#view-terms.active #tm-in",
           note="Watched terms, nothing in the list yet."),
    Screen("131-terms", "/terms", storage=(_WATCHED,), sizes=EVERY, full=True, expect="#tm-body .tm-list tbody tr",
           note="The list by case, the saved searches, the file."),
    Screen("132-terms-added", "/terms", storage=(_WATCHED,), do=("fill:#tm-in=Paul Durand", "click:.tm-form button[type=submit]", "click:[data-fk='tm-ask:all']"), expect="#tm-more .tm-ask",
           note="A term added, and the question asked before everything is erased."),
    Screen("133-report-watched", "/s/{report}?q=term%3A*", storage=(_WATCHED,), sizes=EVERY, scroll="#r2-main@76", expect="#r2-main .r2-watch",
           note="The findings that hold a watched term: which one beside each value, and in the rail by case."),
    Screen("134-report-watched-rail", "/s/{report}", storage=(_WATCHED,), sizes=("mobile",), do=("click:#r2-catbtn", "wait:#r2-rail .r2-rwatch"), expect="#r2-rail.is-open .r2-rwatch",
           note="On a phone, the same in the sheet of the filters."),
    Screen("135-report-watched-detail", "/s/{report}?q=term%3A*", storage=(_WATCHED,), sizes=BOTH, scroll="#r2-main@76", do=("wait:#r2-main .r2-watch", "click:#r2-main .r2-row .r2-open"),
           expect="#finding-drawer.open .fd-watch", note="The detail: the terms it holds, their case, and where they stand."),
    Screen("136-report-searches-menu", "/s/{report}?q=level%3Aleak", storage=(_WATCHED,), sizes=BOTH, do=("click:#r2-qmenu > summary",), expect="#r2-qmenu[open] .tm-keep",
           note="The searches kept, and the one in the field to keep under a name."),
    Screen("137-report-texts-asked", "/s/{report}?view=text", storage=(_WATCHED,), sizes=BOTH, scroll="#r2-query@60", expect="#watch-texts [data-fk=tm-read]",
           note="The text of the pages: what the button does is said before it is pressed."),
    Screen("138-report-texts-found", "/s/{report}?view=text", storage=(_WATCHED,), sizes=EVERY, full=True, scroll="#r2-query@60", do=("click:#watch-texts [data-fk=tm-read]", "wait:#watch-texts .tm-t"),
           expect="#watch-texts .tm-t tbody tr", note="The terms found in the texts, by page, with the words around them."),
    Screen("139-terms-in-my-scans", "/terms", state="related", storage=(_WATCHED,), sizes=EVERY, full=True,
           do=("click:[data-fk='tm-mine:0']", "wait:#tm-body .tm-mine li", "click:[data-fk='tm-mine:1']"), expect="#tm-body .tm-group + .tm-group .tm-mine",
           note="Both cases looked for in my scans: under each term, the domains that have it, the category, the period and the state."),
    # -- the scripts and other files of a site --------------------------------
    Screen("140-scope-site-files", "/scope/" + _ACME, sizes=EVERY, full=True,
           do=("click:#scope-set-files > summary", "click:#scope-files-on"), expect="#scope-files-plan .sc-files tbody tr",
           note="Its scripts, robots.txt and sitemaps asked for: which will be read, in place of how many pages, what is left out."),
    Screen("141-report-site-files", "/s/{files}?q=read_in%3Ascript", state="files", sizes=EVERY, scroll="#r2-main@76",
           expect="#r2-main .r2-infile", note="The values a script gave, found by read_in:script, each saying where it was read."),
    Screen("142-report-site-files-detail", "/s/{files}?q=read_in%3Ascript&in=api_keys", state="files", sizes=BOTH, scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-val",
           note="The detail of a key read in a script: where it was read, and the capture of the script that shows it."),
    Screen("143-report-site-files-cost", "/s/{files}", state="files", do=("click:.r2-scandetails > summary",),
           expect=".r2-scandetails[open]", note="The scan details: how many files were read, in place of how many pages."),
    Screen("144-report-security-txt", "/s/{files}?q=read_in%3Asecurity", state="files", sizes=BOTH, scroll="#r2-main@76",
           expect="#r2-main .r2-infile", note="What its security.txt gave: the contacts, the programme, the key, the other domains."),
    Screen("145-report-disclosure-highlights", "/s/{files}?view=marks", state="files", sizes=BOTH, full=True,
           expect="#r2-main .mk .mk-go", note="The highlights of the security.txt and the ads.txt read: what they hold."),

    # -- an instance that offers Common Crawl (off by default) ------------------
    Screen("64-scope-source-choice", "/scope/" + _ACME, state="commoncrawl", expect="#scope-src:not([hidden]) .seg-opt",
           note="Common Crawl on: the scope page offers a choice of archive."),
    Screen("65-scope-both-archives", "/scope/" + _ACME, state="commoncrawl", sizes=EVERY, full=True,
           do=("click:#scope-src .seg-opt[data-src=both]",), expect="#scope-sources .src-dt",
           note="Both archives: what each holds, Common Crawl's crawls read, the server choosing the captures."),
    Screen("66-report-merged", "/s/{merged}", state="commoncrawl", sizes=EVERY, scroll="#r2-main@76",
           expect="#r2-main .src-b", note="A report made from both archives: W and CC beside each value."),
    Screen("67-report-merged-details", "/s/{merged}", state="commoncrawl", do=("click:.r2-scandetails > summary",),
           expect=".r2-scandetails[open]", note="Its scan details: the archives read, Common Crawl's pages, duplicates and requests."),
    Screen("68-report-merged-finding", "/s/{merged}?cat=emails", state="commoncrawl", scroll="#r2-main@76",
           do=("click:#r2-main .r2-row .r2-open",), expect="#finding-drawer.open .fd-val",
           note="A value seen by both archives: each one's dates and occurrences."),
    Screen("69-legal-commoncrawl", "/legal", state="commoncrawl", scroll="#legal-cc@160", expect="#legal-cc:not([hidden])",
           note="The legal page says what Common Crawl reading means, only when it is on."),

    # -- a scan kept in one file ----------------------------------------------
    Screen("150-archive-save", "/s/{report}", sizes=EVERY, do=("click:#r2-main .r2-row:nth-child(1) .r2-open", "click:[data-fk='case:kept']", "click:#finding-drawer .tl-close-btn",
               "click:#v2-download-btn", "click:#exp-format-group input[value=archive]", "click:#export-drawer .exp-footer .btn-primary"),
           expect="#archive-drawer.open #arc-case", note="Saving the whole scan: what is in the file, that it is in clear, and the case file, not ticked."),
    Screen("151-archive-saved", "/s/{report}", sizes=BOTH, do=("click:#v2-download-btn", "click:#exp-format-group input[value=archive]", "click:#export-drawer .exp-footer .btn-primary", "click:#arc-go"),
           expect="#archive-drawer.open .arc-sum", note="Once it is saved: its checksum, to give by another way."),
    Screen("152-archive-open", "/history", state="imported", sizes=EVERY, do=("click:#hist-import", "archive:#arc-file"),
           expect="#archive-drawer.open #arc-case", note="Opening a file: what is sent, what it proves, and the notes it carries, not taken by default."),
    Screen("153-archive-refused", "/history", state="imported", sizes=BOTH, do=("click:#hist-import", "archive:#arc-file=cut", "click:#arc-go"),
           expect="#archive-drawer.open .arc-say.is-error", note="A file cut short: refused, and why."),
    Screen("154-archive-opened", "/history", state="imported", sizes=BOTH, do=("click:#hist-import", "archive:#arc-file", "click:#arc-case", "click:#arc-go"),
           expect="#view-results.active #res-meta .arc-note", note="The same file opened, its notes taken: the report it gives."),
    Screen("155-report-imported", "/s/{imported}", state="imported", sizes=EVERY, expect="#res-meta .arc-note",
           note="A report opened from a file: what it is, that nothing proves it, its checksum."),
    Screen("156-history-imported", "/history", state="imported", sizes=EVERY, expect="#my-scans .hist-row",
           note="My scans with one that was imported."),
    Screen("157-compare-imported", "/compare/{report2}/{imported}", state="imported", sizes=BOTH, expect="#view-compare.active .cmp-scans",
           note="A scan made here compared with one from a file: the table says which."),

    # -- the other pages ----------------------------------------------------
    Screen("50-history", "/history", state="live", sizes=EVERY, full=True, expect="#my-scans .hist-row",
           note="My scans: finished, failed, running and queued."),
    Screen("51-settings", "/config", sizes=EVERY, full=True, expect="#config-groups input"),
    Screen("56-history-delete-asked", "/history", state="live", do=("click:#my-scans .myscans-del",),
           expect="#my-scans .myscans-del-yes", note="Deleting a scan: the question asked in the row."),
    Screen("52-themes", "/themes", full=True, expect="#themes-grid .theme-card"),
    Screen("53-changelog", "/changelog", full=True, expect="#changelog-list .cl-ver"),
    Screen("54-legal", "/legal", full=True, expect="#view-legal.active"),
    Screen("55-page-not-found", "/no-such-page", expect="#view-notfound.active"),
)

# Hosts a Firefox asks for on its own account (updates, settings, add-ons).
# They are refused like everything else; they are just not blamed on the page.
BROWSER_OWN_HOSTS = ("mozilla.org", "mozilla.com", "mozilla.net", "firefox.com", "mozgcp.net")

# ---------------------------------------------------------------------------

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


# ---------------------------------------------------------------------------
# The browser
# ---------------------------------------------------------------------------

class Sink(socketserver.ThreadingTCPServer):
    """The only way out the browser is given: a proxy on loopback that
    refuses every request and writes down what was asked for.

    A page that reaches for a font CDN, and Firefox itself (updates, add-on
    checks, settings sync), all end here whether or not the machine is
    online. That is what makes a run the same in a sandbox and on a laptop.
    """
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        self.hosts: list[str] = []
        super().__init__(("127.0.0.1", 0), _SinkHandler)
        threading.Thread(target=self.serve_forever, name="capture-sink", daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def page_hosts(self) -> list[str]:
        """Hosts asked for that are not the browser's own business."""
        return sorted({h for h in self.hosts
                       if not any(h == own or h.endswith("." + own) for own in BROWSER_OWN_HOSTS)})


class _SinkHandler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self) -> None:
        try:
            line = self.rfile.readline(4096).decode("latin-1", "replace").split()
        except OSError:
            return
        if len(line) >= 2:
            target = line[1]
            if "://" in target:
                target = target.split("://", 1)[1].split("/", 1)[0]
            self.server.hosts.append(target.rsplit(":", 1)[0].lower())
        try:
            self.wfile.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        except OSError:
            pass


def _prefs(sink_port: int, theme: str, lang: str, touch: bool) -> dict:
    """The disposable profile of one Firefox: no way out but the sink, none of
    the background traffic a fresh profile starts with, and the appearance
    the capture asks for."""
    prefs: dict = {
        # Everything that is not loopback goes to the sink, DNS included.
        "network.proxy.type": 1,
        "network.proxy.http": "127.0.0.1", "network.proxy.http_port": sink_port,
        "network.proxy.ssl": "127.0.0.1", "network.proxy.ssl_port": sink_port,
        "network.proxy.no_proxies_on": "", "network.proxy.allow_hijacking_localhost": False,
        "network.proxy.failover_direct": False, "network.proxy.socks_remote_dns": True,
        "network.dns.disablePrefetch": True, "network.dns.disablePrefetchFromHTTPS": True,
        "network.prefetch-next": False, "network.predictor.enabled": False,
        "network.http.speculative-parallel-limit": 0, "network.trr.mode": 5,
        # Should a lookup still be attempted, it answers "this machine".
        "network.dns.native-is-localhost": True,
        "network.captive-portal-service.enabled": False, "network.connectivity-service.enabled": False,
        "network.http.http3.enable": False,
        # What a new profile would otherwise fetch in its first seconds.
        "app.normandy.enabled": False, "app.normandy.api_url": "", "app.shield.optoutstudies.enabled": False,
        "app.update.auto": False, "app.update.enabled": False, "app.update.disabledForTesting": True,
        "browser.region.network.url": "", "browser.region.update.enabled": False,
        "browser.search.update": False, "browser.shell.checkDefaultBrowser": False,
        "browser.startup.homepage_override.mstone": "ignore", "browser.aboutwelcome.enabled": False,
        "browser.safebrowsing.malware.enabled": False, "browser.safebrowsing.phishing.enabled": False,
        "browser.safebrowsing.downloads.enabled": False, "browser.safebrowsing.blockedURIs.enabled": False,
        "browser.safebrowsing.downloads.remote.enabled": False,
        "browser.safebrowsing.provider.google.updateURL": "", "browser.safebrowsing.provider.google.gethashURL": "",
        "browser.safebrowsing.provider.google4.updateURL": "", "browser.safebrowsing.provider.google4.gethashURL": "",
        "browser.safebrowsing.provider.google5.updateURL": "", "browser.safebrowsing.provider.google5.gethashURL": "",
        "browser.safebrowsing.provider.mozilla.updateURL": "", "browser.safebrowsing.provider.mozilla.gethashURL": "",
        "browser.newtabpage.enabled": False, "browser.topsites.contile.enabled": False,
        "browser.newtabpage.activity-stream.feeds.system.topstories": False,
        "browser.newtabpage.activity-stream.feeds.topsites": False,
        "browser.newtabpage.activity-stream.showSponsored": False,
        "browser.urlbar.quicksuggest.enabled": False, "browser.discovery.enabled": False,
        "browser.translations.enable": False, "browser.ml.enable": False,
        "datareporting.healthreport.uploadEnabled": False, "datareporting.policy.dataSubmissionEnabled": False,
        "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
        "toolkit.telemetry.enabled": False, "toolkit.telemetry.unified": False, "toolkit.telemetry.server": "",
        "toolkit.telemetry.archive.enabled": False, "toolkit.telemetry.newProfilePing.enabled": False,
        "toolkit.telemetry.shutdownPingSender.enabled": False, "toolkit.telemetry.updatePing.enabled": False,
        "toolkit.telemetry.bhrPing.enabled": False, "toolkit.telemetry.firstShutdownPing.enabled": False,
        "toolkit.coverage.opt-out": True, "toolkit.coverage.endpoint.base": "",
        "extensions.update.enabled": False, "extensions.update.autoUpdateDefault": False,
        "extensions.getAddons.cache.enabled": False, "extensions.getAddons.discovery.api_url": "",
        "extensions.systemAddon.update.enabled": False, "extensions.systemAddon.update.url": "",
        "extensions.blocklist.enabled": False, "extensions.htmlaboutaddons.recommendations.enabled": False,
        "media.gmp-manager.url": "", "media.gmp-manager.updateEnabled": False, "media.gmp-provider.enabled": False,
        "services.settings.server": "data:,#remote-settings-dummy/v1",
        "security.remote_settings.crlite_filters.enabled": False, "security.remote_settings.intermediates.enabled": False,
        "security.OCSP.enabled": 0, "security.certerrors.mitm.priming.enabled": False,
        "dom.push.enabled": False, "dom.push.connection.enabled": False, "dom.push.serverURL": "",
        "geo.enabled": False, "geo.provider.network.url": "", "identity.fxaccounts.enabled": False,
        "messaging-system.rsexperimentloader.enabled": False, "nimbus.rollouts.enabled": False,
        # Appearance. The theme and the language of the application itself are
        # set by driver.js; these are what the browser brings: the colour
        # scheme its own controls follow, the language a first visit falls
        # back on, and scrollbars that take no room, so a page is exactly as
        # wide as the size asked for.
        "ui.systemUsesDarkTheme": 1 if theme == "dark" else 0,
        "layout.css.prefers-color-scheme.content-override": 0 if theme == "dark" else 1,
        "intl.accept_languages": "fr-FR, fr" if lang == "fr" else "en-US, en",
        "intl.locale.requested": "fr" if lang == "fr" else "en-US",
        "ui.useOverlayScrollbars": 1, "widget.gtk.overlay-scrollbars.enabled": True,
        "browser.cache.disk.enable": False,
    }
    if touch:
        prefs.update({"ui.primaryPointerCapabilities": 1, "ui.allPointerCapabilities": 1,
                      "dom.w3c_touch_events.enabled": 1})
    return prefs


def _pref_js(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value))


class Firefox:
    """Runs one headless Firefox per picture, each with its own throw-away
    profile, and makes sure none outlives the run."""

    # Inherited library paths point a Nix- or snap-packaged Firefox at the
    # wrong libraries; a proxy variable would send it somewhere else than the
    # sink. MOZ_REMOTE_SETTINGS_DEVTOOLS lets the profile neutralise the
    # settings server.
    _DROP = ("LD_LIBRARY_PATH", "LD_PRELOAD", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
             "http_proxy", "https_proxy", "all_proxy", "no_proxy")
    _NO_SANDBOX = ("MOZ_DISABLE_CONTENT_SANDBOX", "MOZ_DISABLE_GMP_SANDBOX",
                   "MOZ_DISABLE_RDD_SANDBOX", "MOZ_DISABLE_SOCKET_PROCESS_SANDBOX")

    def __init__(self, binary: str, scratch: Path, sink: Sink, *, timeout: float, lang: str,
                 own_sandbox: bool = True) -> None:
        self.binary = binary
        self.profiles = scratch / "profiles"
        self.profiles.mkdir(parents=True, exist_ok=True)
        self.sink = sink
        self.timeout = timeout
        self.lang = lang
        self.env = {k: v for k, v in os.environ.items() if k not in self._DROP}
        self.env["MOZ_REMOTE_SETTINGS_DEVTOOLS"] = "1"
        self.env["MOZ_HEADLESS"] = "1"
        if not own_sandbox:
            self.env.update({name: "1" for name in self._NO_SANDBOX})
        self._running: set[subprocess.Popen] = set()
        self._lock = threading.Lock()
        self.closed = False

    def shoot(self, url: str, out: Path, width: int, height: int | None, *, theme: str, touch: bool) -> str | None:
        """Take one picture. Returns None, or what went wrong."""
        profile = Path(tempfile.mkdtemp(prefix="p-", dir=self.profiles))
        try:
            with open(profile / "user.js", "w", encoding="utf-8") as fh:
                for name, value in _prefs(self.sink.port, theme, self.lang, touch).items():
                    fh.write(f"user_pref({json.dumps(name)}, {_pref_js(value)});\n")
            out.unlink(missing_ok=True)
            # A width alone asks Firefox for the whole height of the page.
            size = f"{width},{height}" if height else str(width)
            command = [self.binary, "--headless", "--no-remote", "--profile", str(profile),
                       f"--window-size={size}", "--screenshot", str(out), url]
            if self.closed:
                return "cancelled"
            process = subprocess.Popen(command, env=self.env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       start_new_session=True)
            with self._lock:
                self._running.add(process)
            try:
                _, stderr = process.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                self._kill(process)
                process.communicate()
                return f"Firefox did not finish within {self.timeout:.0f} s and was killed"
            finally:
                with self._lock:
                    self._running.discard(process)
                self._kill(process)     # children a clean exit may have left behind
            if not out.exists():
                tail = " | ".join(line for line in stderr.decode("utf-8", "replace").splitlines()
                                  if line.strip() and "dconf" not in line)[-300:]
                return f"Firefox exited with code {process.returncode} and wrote no image. {tail}".strip()
            return None
        finally:
            shutil.rmtree(profile, ignore_errors=True)

    @staticmethod
    def _kill(process: subprocess.Popen) -> None:
        # The whole session: Firefox starts content and helper processes.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def close(self) -> None:
        self.closed = True
        with self._lock:
            running = list(self._running)
        for process in running:
            self._kill(process)


def find_firefox(explicit: str | None) -> str:
    for candidate in (explicit, os.environ.get("WAYTRACE_CAPTURE_FIREFOX"), "firefox", "firefox-esr"):
        if candidate and shutil.which(candidate):
            return shutil.which(candidate)
    raise SystemExit("capture: no Firefox found. Install one, or point --firefox "
                     "(or WAYTRACE_CAPTURE_FIREFOX) at its executable.")


# ---------------------------------------------------------------------------
# One picture
# ---------------------------------------------------------------------------

def png_size(path: Path) -> tuple[int, int] | None:
    try:
        with open(path, "rb") as fh:
            head = fh.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


@dataclass
class Shot:
    screen: Screen
    theme: str
    size: str
    full: bool = False

    @property
    def file(self) -> str:
        return f"{self.screen.name}--{self.theme}--{self.size}{'-full' if self.full else ''}.png"


# Past this height the whole-page picture is skipped: Firefox cannot draw a
# surface that tall in one piece.
MAX_FULL_HEIGHT = 30000

_tokens = iter(range(1, 10 ** 9))
_token_lock = threading.Lock()


def _token() -> str:
    with _token_lock:
        return f"shot{next(_tokens)}"


def page_url(base: str, screen: Screen, ids: dict, *, theme: str, lang: str,
             hold: str | None = None, full: bool = False) -> str:
    """The address a browser opens for a screen. Without ``hold`` it is the
    one to paste into a browser to look at the screen by hand."""
    params = [("capture-theme", theme), ("capture-lang", lang)]
    params += [("capture-set", entry) for entry in screen.storage]
    if hold:
        params.append(("capture-hold", hold))
        params += [("capture-do", step) for step in screen.do]
        if screen.scroll and not full:
            params.append(("capture-do", "scroll:" + screen.scroll))
        if screen.expect:
            params.append(("capture-do", "expect:" + screen.expect))
        params += [("capture-do", "reject:" + marker) for marker in LOADING_MARKERS]
    framed = bool(hold and screen.scroll and not full)
    # Only the ids: a screen that sent an e-mail keeps its letters there too,
    # a list, and quote() of it stopped the run at the next screen.
    route = screen.route.format(**{name: quote(value, safe="") for name, value in ids.items()
                                   if isinstance(value, str)})
    return f"{base}{'/__capture__/frame' if framed else '/'}?{urlencode(params)}#{route}"


def take(shot: Shot, server, browser: Firefox, out_dir: Path, lang: str) -> list[dict]:
    """Take a picture, and the whole-page one after it when the screen asks
    for it and the page is longer than the window."""
    results = []
    width, height = VIEWPORTS[shot.size]
    touch = shot.size in TOUCH
    for full in (False, True):
        if full and not (shot.screen.full and results[0]["page_height"] > height * 1.1):
            break
        current = Shot(shot.screen, shot.theme, shot.size, full)
        started = time.monotonic()
        token = _token()
        result = {"file": current.file, "screen": shot.screen.name, "theme": shot.theme, "size": shot.size,
                  "full": full, "route": shot.screen.route, "note": shot.screen.note,
                  "problems": [], "warnings": [], "page_height": 0}
        if full and results[0]["page_height"] > MAX_FULL_HEIGHT:
            result["skipped"] = f"page is {results[0]['page_height']} px tall, too tall to draw in one piece"
            results.append(result)
            break
        url = page_url(server.base_url, shot.screen, server.ids, theme=shot.theme, lang=lang, hold=token, full=full)
        failure = browser.shoot(url, out_dir / current.file, width, None if full else height,
                                theme=shot.theme, touch=touch)
        report = server.take_report(token)
        if failure:
            result["problems"].append(failure)
        if report is None:
            if not failure:
                result["problems"].append("the page never loaded the capture driver")
        else:
            result["problems"] += list(report.get("problems") or [])
            result["warnings"] += ["script error: " + e for e in report.get("errors") or []]
            result["problems"] += ["the page asked for " + u for u in report.get("external") or []]
            result["page_height"] = int(report.get("pageHeight") or 0)
        size = png_size(out_dir / current.file)
        if size is None:
            if not failure:
                result["problems"].append("no readable PNG was written")
        else:
            result["width"], result["height"] = size
            if not full and size != (width, height):
                result["problems"].append(f"picture is {size[0]}x{size[1]}, expected {width}x{height}")
        result["seconds"] = round(time.monotonic() - started, 2)
        results.append(result)
    return results


# ---------------------------------------------------------------------------
# The index
# ---------------------------------------------------------------------------

_INDEX_CSS = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; font: 14px/1.45 system-ui, sans-serif; background: #16171a; color: #e6e6e3; }
header { position: sticky; top: 0; z-index: 2; background: #1d1f23; border-bottom: 1px solid #33363c; padding: 12px 20px; }
h1 { font-size: 16px; margin: 0 0 6px; } h1 small { font-weight: 400; color: #9a9da3; }
.bar { display: flex; flex-wrap: wrap; gap: 8px 14px; align-items: center; }
.bar label { display: inline-flex; gap: 5px; align-items: center; color: #c3c5c9; }
.bar input[type=search] { background: #111214; color: inherit; border: 1px solid #3a3d44; border-radius: 4px; padding: 5px 8px; width: 220px; }
main { padding: 6px 20px 60px; }
section { border-top: 1px solid #2b2e33; padding: 16px 0 8px; }
h2 { font: 600 14px ui-monospace, monospace; margin: 0; }
.route { color: #8f939a; font: 12px ui-monospace, monospace; margin-left: 10px; }
.note { color: #b0b3b8; margin: 4px 0 0; max-width: 90ch; }
.tiles { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; align-items: flex-start; }
figure { margin: 0; background: #1d1f23; border: 1px solid #33363c; border-radius: 6px; padding: 8px; }
figure.bad { border-color: #d0574d; } figure.changed { border-color: #c79a2e; }
figure img { display: block; width: 300px; max-height: 420px; object-fit: cover; object-position: top; background: #000; border-radius: 3px; }
figure.pair img { width: 280px; } .pair .imgs { display: flex; gap: 8px; }
.pair .imgs div { text-align: center; color: #8f939a; font-size: 11px; }
.missing { width: 280px; height: 160px; display: grid; place-items: center; border: 1px dashed #4a4d54; border-radius: 3px; color: #8f939a; }
figcaption { margin-top: 6px; font: 12px ui-monospace, monospace; color: #c3c5c9; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; max-width: 300px; }
.pair figcaption { max-width: 580px; }
.tag { border-radius: 3px; padding: 0 5px; background: #2b2e33; color: #c3c5c9; }
.tag.bad { background: #5a221d; color: #ffb4ab; } .tag.warn { background: #4b3a12; color: #f1cf7a; }
.tag.same { background: #1f3a2a; color: #9fd8b4; } .tag.changed { background: #4b3a12; color: #f1cf7a; }
ul.why { margin: 6px 0 0; padding-left: 16px; color: #ffb4ab; font-size: 12px; max-width: 300px; overflow-wrap: anywhere; }
ul.why.warn { color: #f1cf7a; }
[hidden] { display: none !important; }
"""

_INDEX_JS = """
const boxes = [...document.querySelectorAll('.bar input[type=checkbox]')];
const text = document.querySelector('.bar input[type=search]');
function apply() {
  const on = new Set(boxes.filter(b => b.checked).map(b => b.value));
  const only = name => on.has(name);
  const needle = text.value.trim().toLowerCase();
  document.querySelectorAll('figure').forEach(f => {
    const d = f.dataset;
    let show = on.has('theme-' + d.theme) && on.has('size-' + d.size) && (d.full === '1' ? on.has('full') : true);
    if (only('problems') && d.bad !== '1') show = false;
    if (only('changed') && d.changed !== '1') show = false;
    if (needle && !d.screen.includes(needle)) show = false;
    f.hidden = !show;
  });
  document.querySelectorAll('section').forEach(s => { s.hidden = !s.querySelector('figure:not([hidden])'); });
}
boxes.forEach(b => b.addEventListener('change', apply));
text.addEventListener('input', apply);
apply();
"""


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def write_index(out_dir: Path, results: list[dict], summary: dict, compare: Path | None) -> Path:
    """A self-contained page listing every picture, by screen. With a
    directory to compare with, each picture sits next to the one of the same
    name there."""
    esc = html.escape
    by_screen: dict[str, list[dict]] = {}
    for result in results:
        by_screen.setdefault(result["screen"], []).append(result)
    other_rel = os.path.relpath(compare, out_dir) if compare else None
    other_files = {p.name for p in compare.glob("*.png")} if compare else set()
    sections = []
    for name, shots in by_screen.items():
        tiles = []
        for shot in shots:
            if shot.get("skipped"):
                continue
            file = shot["file"]
            bad = bool(shot["problems"])
            classes, tags, changed = ["bad"] if bad else [], [], False
            tags.append(f'<span class="tag">{esc(shot["theme"])}</span><span class="tag">{esc(shot["size"])}'
                        f'{" full" if shot["full"] else ""}</span>')
            if shot.get("width"):
                tags.append(f'<span>{shot["width"]}×{shot["height"]}</span>')
            image = f'<a href="{esc(file)}" target="_blank"><img loading="lazy" src="{esc(file)}" alt="{esc(file)}"></a>'
            if compare:
                classes.append("pair")
                if file in other_files:
                    same = _digest(out_dir / file) == _digest(compare / file)
                    changed = not same
                    tags.append(f'<span class="tag {"same" if same else "changed"}">{"identical" if same else "changed"}</span>')
                    before = (f'<a href="{esc(other_rel)}/{esc(file)}" target="_blank">'
                              f'<img loading="lazy" src="{esc(other_rel)}/{esc(file)}" alt="before"></a>')
                else:
                    changed = True
                    tags.append('<span class="tag changed">new</span>')
                    before = '<div class="missing">not in the other run</div>'
                if changed:
                    classes.append("changed")
                image = (f'<div class="imgs"><div>{before}before</div><div>{image}after</div></div>')
            if bad:
                tags.append('<span class="tag bad">failed</span>')
            elif shot["warnings"]:
                tags.append('<span class="tag warn">warning</span>')
            why = ""
            if shot["problems"]:
                why += '<ul class="why">' + "".join(f"<li>{esc(p)}</li>" for p in shot["problems"]) + "</ul>"
            if shot["warnings"]:
                why += '<ul class="why warn">' + "".join(f"<li>{esc(w)}</li>" for w in shot["warnings"]) + "</ul>"
            tiles.append(
                f'<figure class="{" ".join(classes)}" data-screen="{esc(name)}" data-theme="{esc(shot["theme"])}" '
                f'data-size="{esc(shot["size"])}" data-full="{int(shot["full"])}" data-bad="{int(bad)}" '
                f'data-changed="{int(changed)}">{image}<figcaption>{"".join(tags)}</figcaption>{why}</figure>')
        first = shots[0]
        note = f'<p class="note">{esc(first["note"])}</p>' if first.get("note") else ""
        sections.append(f'<section><h2>{esc(name)}<span class="route">#{esc(first["route"])}</span></h2>'
                        f'{note}<div class="tiles">{"".join(tiles)}</div></section>')
    gone = ""
    if compare:
        missing = sorted(other_files - {r["file"] for r in results})
        if missing:
            gone = ('<section><h2>only in the other run</h2><p class="note">'
                    + ", ".join(esc(m) for m in missing) + "</p></section>")
    themes = sorted({r["theme"] for r in results})
    sizes = [s for s in VIEWPORTS if any(r["size"] == s for r in results)]
    checks = "".join(f'<label><input type="checkbox" value="theme-{t}" checked>{t}</label>' for t in themes)
    checks += "".join(f'<label><input type="checkbox" value="size-{s}" checked>{s}</label>' for s in sizes)
    checks += '<label><input type="checkbox" value="full" checked>whole page</label>'
    checks += '<label><input type="checkbox" value="problems">failed only</label>'
    if compare:
        checks += '<label><input type="checkbox" value="changed">changed only</label>'
    title = (f'{summary["taken"]} captures, {summary["failed"]} failed, {summary["seconds"]:.0f} s'
             + (f', compared with {esc(str(compare))}' if compare else ""))
    page = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>WayTrace captures</title>'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><style>{_INDEX_CSS}</style></head>'
            f'<body><header><h1>WayTrace captures <small>{title} · language {esc(summary["lang"])}</small></h1>'
            f'<div class="bar"><input type="search" placeholder="screen name…">{checks}</div></header>'
            f'<main>{"".join(sections)}{gone}</main><script>{_INDEX_JS}</script></body></html>')
    path = out_dir / "index.html"
    path.write_text(page, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

def plan(only: str | None, themes: list[str], sizes: list[str]) -> list[Shot]:
    patterns = [p.strip() for p in (only or "").split(",") if p.strip()]
    shots = []
    for screen in SCREENS:
        if patterns and not any(fnmatch.fnmatch(screen.name, p) or p in screen.name for p in patterns):
            continue
        for size in screen.sizes:
            if size not in sizes:
                continue
            shots += [Shot(screen, theme, size) for theme in themes]
    return shots


def _args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="capture.py", description="Offline screenshots of every screen of the WayTrace interface.")
    parser.add_argument("--out", help="directory the pictures and index.html are written to")
    parser.add_argument("--only", help="screens to take: a name, a part of one, or a pattern such as '3*'; "
                                       "several separated by commas")
    parser.add_argument("--theme", choices=("dark", "light", "both"), default="both")
    parser.add_argument("--viewport", choices=tuple(VIEWPORTS) + ("all",), default="all")
    parser.add_argument("--lang", choices=("en", "fr"), default="en")
    parser.add_argument("--compare", help="directory of an earlier run: index.html shows each picture next to "
                                          "the one of the same name there")
    parser.add_argument("--jobs", type=int, default=0, help="browsers running at once (default: by CPU count)")
    parser.add_argument("--timeout", type=float, default=90.0, help="seconds one Firefox may take (default 90)")
    parser.add_argument("--firefox", help="Firefox executable (default: the one on PATH)")
    parser.add_argument("--port", type=int, default=0, help="loopback port of the capture server (default: a free one)")
    parser.add_argument("--no-browser-sandbox", action="store_true",
                        help="switch off Firefox's own process sandbox, for a container where it cannot start")
    parser.add_argument("--list", action="store_true", help="print the catalogue and exit")
    parser.add_argument("--serve", action="store_true",
                        help="start the seeded instance and keep it up to browse by hand (Ctrl+C to stop)")
    parser.add_argument("--verbose", action="store_true", help="show the application's own log")
    args = parser.parse_args(argv)
    if not (args.out or args.list or args.serve):
        parser.error("--out is required")
    return args


def _serve(server, lang: str) -> int:
    import offline
    server.advance(offline.STATES[-1])    # every scan the addresses below name exists by then
    print(f"WayTrace, seeded and offline, at {server.base_url}  (Ctrl+C to stop)")
    for screen in SCREENS:
        if screen.state in ("fresh", "empty"):
            continue    # the wizard is completed and the history filled by now
        print(f"  {screen.name:32} {page_url(server.base_url, screen, server.ids, theme='dark', lang=lang)}")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _args(argv)
    themes = ["dark", "light"] if args.theme == "both" else [args.theme]
    sizes = list(VIEWPORTS) if args.viewport == "all" else [args.viewport]
    shots = plan(args.only, themes, sizes)
    if args.list:
        for screen in SCREENS:
            print(f"{screen.name:32} #{screen.route:34} {screen.state:7} {','.join(screen.sizes)}"
                  f"{'  +full' if screen.full else ''}")
        return 0
    if not shots and not args.serve:
        print("capture: nothing in the catalogue matches", file=sys.stderr)
        return 2
    if args.verbose:
        os.environ["LOG_LEVEL"] = "INFO"
    try:
        import offline
    except ImportError as exc:
        print(f"capture: {exc}. Run this with the Python of the backend's virtualenv.", file=sys.stderr)
        return 2

    # Being stopped (Ctrl+C, or a plain kill from a script) must go through the
    # clean-up below: browsers killed, server stopped, scratch files removed.
    # SIGINT is reset because a shell starts background jobs with it ignored.
    def _stopped(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, _stopped)
    signal.signal(signal.SIGTERM, _stopped)

    started = time.monotonic()
    compare = Path(args.compare).resolve() if args.compare else None
    if compare and not compare.is_dir():
        print(f"capture: --compare {compare} is not a directory", file=sys.stderr)
        return 2
    out_dir = Path(args.out).resolve() if args.out else None
    scratch = Path(tempfile.mkdtemp(prefix="waytrace-capture-"))
    server = offline.CaptureServer(scratch / "instance", port=args.port, spaced=True)
    sink = browser = None
    results: list[dict] = []
    interrupted = False
    try:
        try:
            server.start()
        except ImportError as exc:
            print(f"capture: {exc}. Run this with the Python of the backend's virtualenv.", file=sys.stderr)
            return 2
        if args.serve:
            return _serve(server, args.lang)
        out_dir.mkdir(parents=True, exist_ok=True)
        sink = Sink()
        browser = Firefox(find_firefox(args.firefox), scratch, sink, timeout=args.timeout, lang=args.lang,
                          own_sandbox=not args.no_browser_sandbox)
        jobs = args.jobs or max(2, min(8, (os.cpu_count() or 4) // 2))
        print(f"capture: {len(shots)} pictures to take ({len({s.screen.name for s in shots})} screens), "
              f"{jobs} browsers at a time, server on {server.base_url}", flush=True)
        for state in offline.STATES:
            batch = [s for s in shots if s.screen.state == state]
            if not batch:
                continue
            server.advance(state)
            with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
                futures = [pool.submit(take, shot, server, browser, out_dir, args.lang) for shot in batch]
                try:
                    for future in concurrent.futures.as_completed(futures):
                        for result in future.result():
                            results.append(result)
                            if result.get("skipped"):
                                print(f"  skipped {result['file']}: {result['skipped']}", flush=True)
                            elif result["problems"]:
                                print(f"  FAILED  {result['file']}: {'; '.join(result['problems'])}", flush=True)
                            elif args.verbose:
                                print(f"  ok      {result['file']} ({result['seconds']} s)", flush=True)
                except KeyboardInterrupt:
                    interrupted = True
                    browser.close()
                    for future in futures:
                        future.cancel()
                    break
    except KeyboardInterrupt:
        interrupted = True
    except RuntimeError as exc:
        print(f"capture: {exc}", file=sys.stderr)
        return 2
    finally:
        if browser is not None:
            browser.close()
        blocked = list(server.guard.blocked)
        notes = list(server.notes)
        server.stop()
        if sink is not None:
            sink.shutdown()
            sink.server_close()
        shutil.rmtree(scratch, ignore_errors=True)

    if out_dir is None or not out_dir.is_dir():
        return 1
    order = {shot.file: i for i, shot in enumerate(
        s for shot in shots for s in (shot, Shot(shot.screen, shot.theme, shot.size, True)))}
    results.sort(key=lambda r: order.get(r["file"], 0))
    taken = [r for r in results if not r.get("skipped")]
    failed = [r for r in taken if r["problems"]]
    page_hosts = sink.page_hosts() if sink else []
    seconds = time.monotonic() - started
    summary = {
        "taken": len(taken), "failed": len(failed), "warnings": sum(1 for r in taken if r["warnings"]),
        "skipped": len(results) - len(taken), "seconds": round(seconds, 1), "lang": args.lang,
        "themes": themes, "sizes": sizes, "only": args.only or "",
        "network_guard": blocked, "browser_refused_hosts": sorted(set(sink.hosts)) if sink else [],
        "page_hosts": page_hosts, "interrupted": interrupted, "notes": notes,
    }
    (out_dir / "captures.json").write_text(
        json.dumps({"summary": summary, "captures": results}, indent=1), encoding="utf-8")
    index = write_index(out_dir, results, summary, compare)

    print(f"\ncapture: {len(taken)} pictures in {seconds:.0f} s, {len(failed)} failed"
          + (f", {summary['warnings']} with warnings" if summary["warnings"] else "")
          + (f", {summary['skipped']} skipped" if summary["skipped"] else ""))
    print(f"         index: {index}")
    for result in failed:
        print(f"  FAILED {result['file']}: {'; '.join(result['problems'])}")
    if blocked:
        print("  NETWORK GUARD: the server tried to leave loopback: " + "; ".join(sorted(set(blocked))))
    if page_hosts:
        print("  NETWORK GUARD: a page asked the browser for " + ", ".join(page_hosts) + " (refused)")
    if sink and set(sink.hosts) - set(page_hosts):
        print("         refused to the browser itself: " + ", ".join(sorted(set(sink.hosts) - set(page_hosts))))
    for note in notes:
        print("  NOTE: " + note)
    if interrupted:
        print("  interrupted before the end")
    return 1 if (failed or blocked or page_hosts or interrupted) else 0


if __name__ == "__main__":
    sys.exit(main())

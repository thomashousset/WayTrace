# Changelog

## v3.4.0

A report is now read the same way from its first opening to the hundredth:
one bar and one field for its seven views, in the order of the work; the
detail of a value from its proof to the farthest pivot; one drawer for every
export; one word for each state and the same signs in every view. Highlights
state a dated fact and give no advice. Technologies give their version where
the pages and their headers do.

**If you run your own instance, read this before updating.**

- Nothing has to change in `.env`, and there is no database migration.
- `--depth standard`, the default of the command line and of the API, now
  reads what Standard reads on the scope page: 50 captures a year at most,
  spread over the year, its first and last kept. It used to read every
  distinct capture up to the ceiling of the instance, as `full` still does.
- The extraction changed: a scan records extractor 4. A highlight no longer
  carries `pivot_tip`; scans made before keep theirs. A value missing when its
  page was last read, with later captures left unread, is now "Removed" and
  no longer "Not read again"; the unread captures are counted beside it.
- A `.waytrace` file can now say where the version of a technology was read
  (`source`). WayTrace 3.3 opens such a file and leaves that field out.

**The views.** Findings, Cards, Page text, Page changes, URLs, Timeline and
Highlights sit in that order, all in sight. The same field filters each of
them, and a line under its name says what the view shows. Filters, Period,
Display and Searches keep their names and their place in every view.

**The detail of a value.** The value, then "Copy proof", then the review (to
check, kept, set aside, a note) as one control on its own line, then the
dated facts, the captures that show it, the other scans, the shared
identifiers, and the services outside last; nothing is said of what has
nothing. Each "Show all" opens its own list. The other scan of a value is
named by its day.

**One word for a thing.** "Removed", "Not read again", "Page gone", "Not
captured since" and "Undetermined" (which was "No proof") are said and drawn
the same way in the findings, the URLs, the exports and the command line.
The sorting of a report is its review everywhere: `review:kept`, and in
French `classement:retenue` (`dossier:` still reads).

**Exports.** One drawer for every format: the findings it takes first, the
review with them, then the formats in four groups. The whole scan as JSON or
CSV says it is the file of the server. The Copy menu copies the values, the
table or, for ticked values, their proofs.

**Colours and signs.** No yellow is left: the years are green, and only the
last one is orange. Context, Background and Not captured since have signs of
their own, and a choice, a 404 or a count can be seen without colour. On a
phone the chart is reduced and leaves the values the screen.

**Before a scan.** The first-run wizard asks for the contact, then the name.
The wait on the capture index is one line that says how long it may take.
The scope page opens on the depth you last picked there; Enter, then Enter
again, launches the scan. In the settings, "Back to safe values" is gone (it
could shorten the retention and lose older scans at the next clean-up): each
line keeps its own Reset, and "No limit" waits for Save.

**Back and the keyboard.** On a phone, Back closes the detail, the sheet of
the filters or the drawer of the exports before it leaves the report, and
finds a list where it was left. j and k go on from the detail; the h and n
shortcuts are gone.

**The mark.** favicon.ico holds the mark from 16 to 256 px, and the mark
heads the exported HTML report, the printed sheet and the maintenance page.

**Results that were wrong.** A resume page of the capture index answered 503
is asked again, as the first page is: an index read in part lost the hosts
at the end of the alphabet. A server version is dated by the captures whose
headers were read, and the versions of a CMS or a library stay in their
category. Standard spreads its captures over the year instead of taking each
year's first fifty.

## v3.3.0

A report now dates a value between two captures, hands over its proof in one
copy, and links further: identifiers worked out from what the pages give, your
watched terms against every scan you kept, accounts of networks long gone,
audience tools from before 2015, security.txt and ads.txt. It is also more
often right: a review of the whole tool corrected some two hundred results that
were said with more certainty than the pages give.

**If you run your own instance, read this before updating.**

- Nothing has to change in `.env`, and there is no database migration. Some
  settings now refuse a value out of their bounds instead of starting with it
  (the bounds are in `.env.example`). `ARCHIVE_RETRY_COUNT` goes to 3 at most:
  a higher value did nothing.
- A `.waytrace` file is now written in format 3. This version reads formats 1
  to 3; an earlier version refuses a format 3 file as newer.
- The extraction changed: a scan records extractor 3. Against a scan made
  before, a value only one of the two has, on a page both read, is said to be
  possibly WayTrace's doing and not the site's.

**Dates.** A value whose appearance is proved now says between which two
captures it came: the last reading of its page without it, and the first with
it, each a link to its capture. The CSV and JSON Lines exports carry it
(`absent_before_at`, `absent_before_url`), and so does the case file.

**Proof.** "Copy the proof" in the detail of a finding, or for a selection,
gives the value whole, its category, its period to the second, its state and
the captures that show it, ready to paste in a note. "Copy the table" gives the
rows on screen, in their order, ready for a spreadsheet, with the same
protection against formulas as the CSV.

**Links.** Identifiers worked out without asking anything of anyone (the
project of an OAuth client, a Sentry organisation, a Slack workspace, a
Telegram bot) join "Same identifier" and the search across scans. Your watched
terms can be looked for in every scan you kept, without the list leaving your
browser. Nine networks long gone or recent are read, with decoys for what only
looks like an account. Xiti, StatCounter, Chartbeat, Quantcast, AddThis and
Disqus give their account and site numbers.

**Files of the site.** security.txt, ads.txt and app-ads.txt are read from the
archive, field by field: contacts, policies, the sellers a site declared.

**Journal.** The timeline groups what left or came with the same capture, pages
gone included, one line per event, opened in place.

**Page text.** A search in the text of the pages gives the exact count, and
each address with its dates.

**Reading.** While a filter is on, the categories with nothing that matches
fold. "Sort by" is shown at every width. On a phone, each line of a mixed list
says its category.

**Results that were wrong.** Among others: a page moved to https, an empty
capture or a page without a declared encoding no longer makes values
"Removed"; phone numbers of other countries are no longer written in +33, and
French ones are no longer cut; company numbers with non-breaking spaces are
found; a library's version is no longer taken for its plugin's, nor the first
page's version spread over the whole period; a CDN, an avatar or a word in an
article no longer makes a host; links, widgets and examples are no longer the
site's own accounts; public keys and documentation examples are no longer
leaks; escaped text in scripts is read, and no longer invents subdomains and
e-mails; five sizes of one logo are no longer five changes of icon. A scan
stopped by refusals or cuts says it is partial, and an index read in part says
so.

**Exports.** The CSV opens with its accents in Excel, and a semicolon no longer
gets past the protection against formulas. STIX and MISP keep what was read
apart from what was not. The printed sheet no longer carries the private link
of the scan nor the other domains of the person.

**Command line and settings.** Asking for a category that is off or misspelt
stops with a message instead of a scan that finds nothing; Ctrl-C, an
unreadable database or a full disk say so in a sentence.

## v3.2.1

The capture index is read where it used to fail.

- Nothing has to change in `.env`, and there is no database migration.
- A look at a domain often ended in an error. archive.org holds a
  request for five seconds, then answers `503` when it has no room, whatever is
  asked; and one good answer in five came after the 45 s a request was given.
  The index is now asked once, with 90 s to answer, and again up to three times
  after a `503`: four requests at most, where it was five. The second query, in
  another shape, is gone: it seldom answered when the first had not.
- A connection to the index that is not made is given up after 15 s, and a pause
  archive.org asks for is said as such.
- After a failure, the scope page says when trying again is worth it: until
  then the server answers at once with the same failure, and sends nothing.
- A request refused as invalid no longer stays in memory.

## v3.2.0

A report now gathers what it knows of one person, one company or one machine,
marks the names and numbers you follow, and can be kept in a file or handed to a
colleague. More is found on a page, and a scan can also read the scripts of a
site. A sample report opens from the home page, without a scan.

**If you run your own instance, read this before updating.**

- Nothing has to change in `.env`, and there is no database migration.
- A scan can now be opened from a file. `SCAN_IMPORT_ENABLED=0` turns that off; it
  is always off where `CONFIG_PANEL_ENABLED=0`.
- More names of people are read (see below), and that category is on by default.
  If your instance is open to others, decide whether you want it, and say so in
  your legal page.
- `/api/example-scan` answers with the sample report where it used to answer 404.
  `EXAMPLE_SCAN_DOMAIN` still comes first.

**What changed its meaning, if you compare with an older scan.**

- **A value the older scan lacks may have been there all along.** This version
  recognises more people, addresses, phone numbers and accounts, and drops some
  that were never one. A scan now records which version read its pages. Against
  one made before 3.2, a value only one of the two has, on a page both read, is
  said to be possibly WayTrace's doing and not the site's, and is folded at the
  end of its list. Dates, numbers of captures and states are compared only where a
  capture made since the older scan settles them. A category the older scan did
  not have is listed as not searched.
- Some values are written another way: `jean@nospam.acme.fr` is now
  `jean@acme.fr`, an address escaped in a mail link is decoded, a phone number that
  ended a sentence is whole. A name in capitals, without its accents or with the
  family name first in capitals is the same person as the name written plainly.
- Between a scan that read the scripts of the site and one that did not, what
  the scripts gave is listed as coming from an address the other did not read.

**Cards.** A new view of the report gathers what designates the same person or
account, the same organisation, the same machine or service account, with its
dates, its pages and its captures. Each line says why it is there: the same
identifier, the word of a page, or your own decision. Names that only look alike
are listed apart, for you to put together or not; nothing is joined on a
resemblance. Your decisions stay in your browser, with the case file.

**Watched terms.** Keep the names, e-mails, phone numbers, domains and
identifiers you follow in a list, by case: typed, pasted or read from a file. Each
report marks the findings that hold one and says which, `term:*` lists them, and a
button looks for all of them in the text of the archived pages. The list stays in
your browser, which does the comparing: no term is sent to the server, written in
the address of a report or put in an HTML export. A search can be kept under a
name too, and run again on any report.

**The files of a site.** A scan can also read the scripts, `robots.txt` and
sitemaps the archive kept, where API routes, internal machines and keys are often
written. It is off by default. They take the place of pages, one in five at most,
and archive.org gets no more requests than without them, nor does Common Crawl.
Known libraries are left out, and one capture of each content is read. The scope
page says which files, and how many pages they replace; in the report,
`read_in:script` lists what a script gave. `--site-files` on the command line,
`config.site_files` in the API.

**A scan in one file.** Export, "WayTrace archive…", saves a whole scan: findings,
captures, addresses, page texts and icons. "Open a file" in My scans opens it in
any WayTrace, with every view, without asking archive.org for anything;
`python -m waytrace export` and `import` do the same. The file is not encrypted,
and holds the secrets and the personal data of the report as they were read. Your
case file goes with it only if you tick the box; it is added in your browser and
never sent to the server. An imported scan says everywhere that it is one: the
checksum tells that a file is the one that was saved, not that what it says is
true. The format is in `docs/ARCHIVE_FORMAT.md`.

**More found, less invented.** People are read in legal notices, tables and team
pages, and each says what made it a name. E-mail addresses hidden from robots,
in words, in pieces or backwards, are put back together. German and Spanish phone
numbers, postal addresses and companies are read in the text of a page. Two new
categories make 73: the names of machines of an internal network
(`srv-files01`, `sql01.corp.acme.local`), and the company numbers of eleven European
countries other than France, checked where they carry a check digit. On fictional pages
written for this and kept apart, the values found went from 32% to 83%;
`python -m tests.extraction_bench` gives the figures category by category. Real
pages will give less.

**A sample report.** The home page opens a complete report of a
fictitious company: no scan, no account, no request to an archive. Every view, the
comparison and the exports work on it. Its data is said to be invented everywhere,
it stays out of your history and of the searches across your scans, and it cannot
be saved as an archive. Every
report now explains its states where they filter, offers searches made from its
own data, and says which filter leaves a list empty.

**Fixed.** The table of the Syntax menu was empty in English. On a tablet, the
name of the search field in the bar was cut. Enter in the search of the page texts
drew its results twice, and took the keyboard off the first ones. A machine
without root certificates was told that archive.org refused the request, and its
scans were paused: it is told what is wrong, and `SSL_CERT_FILE` repairs it. The coordinates of
a drawing passed for French company numbers, and the time a WordPress cache was
emptied for the version of its plugins.

## v3.1.0

The report opens on its findings, under a drawing of the site's history, with a
search language and links from one value to another. Every value says what
became of it and on what proof. A scan asks archive.org for fewer pages, and
stops when it is refused.

**If you run your own instance, read this before updating.**

- Nothing has to change in `.env`. Database migrations 26 to 28 run at start.
  The scans already saved are then read one by one, beside the server, for what
  they have in common: with hundreds of them it takes a few minutes, during which
  a search says how many are left.
- If you start uvicorn with a command of your own, add `--no-proxy-headers`:
  without it, uvicorn believes the `X-Forwarded-For` of a request that comes
  from the same machine even with `TRUST_PROXY_HEADERS=0`. The image, the
  compose files and the README have it.
- `waytrace.log` is turned over every day and deleted after
  `SCAN_RETENTION_DAYS`, as was always intended: on a small instance it was
  never deleted. It names the domains looked up.
- The archive.org settings have bounds. A value outside them, in `.env` or
  saved on the Settings page, is brought back to the nearest one at start, with
  a line in the log. `SNAPSHOT_CAP_MULTIPLIER`, which changed nothing, is gone.

**What changed its meaning.**

- "Still there" is said only of a value on a page captured less than a year
  before the last capture of the domain. The others have a state of their own:
  "Not captured since" (it was there, nobody has looked for long), "Page gone"
  (its page has answered 404 or 410 since, or redirects), "Not read again" (more
  recent captures exist, this scan did not read them), "Removed", and "No proof"
  when nothing settles it. Each comes with its day and the capture to open.
- "Removed" is said less often, and better: a page cut short, an anti-robot
  screen, an outage page or the empty shell of an application no longer passes
  for a page without the value.
- A page is dated by the capture archive.org really gave, which can be years
  away from the one asked for.
- The count of a finding is the number of captures that show it, once each. It
  does not compare with the count of a scan made by 3.0, and the comparison of
  two scans leaves it out.
- JWT tokens are written another way: their first characters, then a short
  fingerprint. Against an older scan they all look new. So do some links,
  documents, feeds and frames, now known by the address they lead to; in
  return, a site that moves to https no longer has all of them "removed" and
  "appeared" at once.
- On the command line and in the API, `standard` and `full` read the same
  thing, every distinct capture up to the instance ceiling. That was already so;
  the help said they were the depths of the interface, which read fewer.

**The report is a table to work in.** The three summary cards are gone, the
highlights are a view of their own and none is left out. The search field takes
words, fields, exclusions, dates, ranges and regular expressions, on the value
and on everything noted beside it, and says why a row is there. Rows gather by
page, host, year, state, form, extension or any noted field. The timeline and
the addresses of the site are tables too, and the years filter them all.

**From one value to the others.** The detail of a finding lists the findings
that carry the same identifier (an address in a comment and in a connection
string, a database and its dump), then what is worth comparing for its kind.
"Look elsewhere" names the outside services where a value can be searched and
what each one learns by it; nothing opens without a click, nothing is offered
for a secret, and an address of the target is copied rather than opened.

**From one scan to the others.** An address, an account, a company number, the
same Google Analytics, the same icon, the fingerprint of the same password: what
a report has in common with your scans of other domains is written beside the
value. Its detail gives the period and the state there, and opens the other
report on it. The filters have a line for each of those domains, `scan:*` lists
everything shared, and the table can be gathered by the other scan. My scans
looks a value up in every scan, and so do `POST /api/search` and
`python -m waytrace search`. Only what names somebody or something is compared,
never the libraries, the fonts or the paths; a secret is known by its fingerprint
alone. The index stays in the database of the instance, sends nothing, and goes
with the scan.

**The site drawn year by year.** One layer per year of first appearance, as
thick as what is left of it: at the top of the report, where it chooses the
years, on the page of a running scan, in the list of scans, and on the home page
with an example. Where two of the things a site ran on (engine, server, host,
front page) changed together, a line marks it, and each part is named:
"WordPress, PHP 5.4".

**What changed on each page.** A new view compares the captures of a page the
scan read, from one to the next: the lines that went and came, between which
dates, the findings that left with them. It opens on the pages that changed
most, and is one click away from an address and from a finding ("What changed
when it went"). Two captures are set side by side, any two, and every step has
its own link. A date, a counter or a line that moved is not counted as a change
but is shown and named; a number that could be a street, a price or a telephone
always counts. Where a text was not kept, the view says so and draws nothing
from it. No request is added and no text is kept that was not: the pages keep
their line breaks, in the place of a space. A scan made before 3.1 is compared
sentence by sentence. Also in the API, and as `python -m waytrace changes`.

**A case file.** Mark a finding to check, kept or set aside, and write a note,
from the detail, from the keyboard or for a whole selection. It stays in your
browser, per domain, is found again in the next scan of the site, and can go
with the exports.

**The findings leave with their proof.** From the ones you kept, ticked or
filtered, the page writes a report in Markdown: what the scan read and did not,
each finding with its dates to the second, its captures and your note, and the
limits of the method. It can be printed, with the address of each capture. The
same choice goes out as a STIX 2.1 bundle or a MISP event, with the TLP marking
you pick; no value is called an indicator for having been on an archived page.
All three are built in the browser, notes included, and work from a report saved
as an HTML file, which now has an Export button.

**The reader chooses the layout.** A Display menu: table, compact list, long
values in full or values alone, the columns, the size of the text, the place of
the detail. The default theme is a new one, neutral, whose colours go to the
years; the amber one stays as Ambre, with Cyanotype and Microfilm beside it.

**Two scans compared without invention.** A category one of the two did not
search is named as such, no longer counted as gone: each scan records the
categories it searched. Against a scan made with 3.0, the new way of working out
dates and counts is not reported as a change of the site.

**Fewer requests to archive.org.** A scan launched from the interface asked for
every capture chosen, copies included. It now asks for one of each content and
counts the others as read, at their date; the page says both numbers. A dropped
request was sent a second time behind WayTrace's back, by the HTTP library: no
longer. The capture index has a pace of its own, two requests at a time and 15 a
minute, and nothing the settings hold goes past 120 requests in any minute.

**Pages kept on disk, if you ask for it.** With `PAGE_CACHE_ENABLED=true`, or
the setting of that name, the pages read from archive.org stay on this server's
disk, and scanning a domain again does not ask for them twice. Off by default:
they can hold secrets and personal data, and are not encrypted. They go with the
last scan that read them, and never stay longer than the scans do.

**A refusal is taken as one.** A `403`, or a page saying that access is blocked,
counted as a good answer, and a scan went on asking for the rest. One now holds
every request for 15 seconds; three in a row on different addresses, or five on
any, end the scan and leave archive.org alone for 15 minutes, then longer. A `Retry-After` is
honoured up to an hour, given in seconds or as a date. Scans in the queue wait
for the end of a pause instead of ending empty, and a scan that read nothing, or
was refused most of its pages, is no longer handed back in place of a new one.

**A scan keeps what it has read.** One page the extraction does not come back
from costs that page and no longer the scan. A scan that meets its time limit
while reading is saved with what it has.

**More found, fewer false leaks.** A new category, passwords and secrets given
next to their name (`DB_PASSWORD`, `clientSecret`, an `Authorization` header),
makes 71. The files with a sensitive name that the archive holds and no page
links to are listed, at no extra request; a file a page names and nobody ever
served is a name to check, no longer a leak. ADO.NET and ODBC connection strings
are read, and the secret key of a Supabase project is told from the public one.
Passwords given without quotes are found too: what print_r and var_dump print,
configuration files, "Password: ..." in the text of a page. What only may be one
is masked where a page is quoted, not reported.
Brochures, backup guides, the connection strings of a documentation and the
default address of a router are no longer leaks.

**What a report leaves out is said.** Comments are kept up to 5,000 characters
instead of being thrown away past 500, a hidden field keeps every form it was
in, an internal address up to ten contexts, a folder the names of all its
captures. A text cut short ends with "…" and gives its full length, titles and
meta tags included, and the report counts what it had to leave out. Quoting more
of a page does not quote its passwords: they are masked there too, and in the
text search.

**Exports and API.** The captures a scan read are in the JSON and JSON Lines
exports, and each finding gives the numbers of those that show it. The CSV gains
five columns at the end: `last_source`, `captures`, `presence`, `presence_at`,
`proof`. In JSON Lines, `presence` has new values (`present`, `quiet`,
`unread`, `page_gone`) beside the old ones; the schema version stays 1.
[docs/SCHEMA.md](docs/SCHEMA.md) describes all of it.

**What WayTrace says of itself is checked.** The legal page said that the domain
typed is never sent to the server. It is, as soon as you press Scan, since the
server is what asks archive.org. The page now lists what is sent, to whom, what
is kept and for how long, the README does too, and tests hold the figures of
both against the code. The depths, the waiting lines and several documents were
corrected in the same way.

Also: "Restart now" no longer stops a server started with `--reload` or
`--workers`, it says what to do; a small number of pages covers the whole
history of a site instead of its first years; choosing the pages of a large site
no longer holds the server; two shapes of page that took minutes to read take
seconds; no regular expression received in a link can freeze the report;
the interface has a new mark, and a phone has a domain field in its bar.

## v3.0.0

A new interface, twenty-two new kinds of findings, a dated inventory of every
address the archive knows, a command line, an optional second archive, and a
scan that reads pages in full while asking archive.org for less.

**If you run your own instance, read this before updating.**

- WayTrace now answers only to its own host names. Reached through a name of
  its own (a domain, a reverse proxy), set `ALLOWED_HOSTS=your.name`; until
  then it answers `400 Invalid Host header` with that advice.
- Behind a reverse proxy, set `TRUST_PROXY_HEADERS=1`. Proxy headers are
  ignored until you do, and every visitor then counts as one for the
  per-address limits.
- `CORS_ORIGINS` is empty by default: an interface served from another origin
  has to be listed there.
- `ARCHIVE_RATE_MIN` drops from 60 to 20 requests a minute, so that a refusal
  from archive.org really halves the rate, and `SCRAPE_DELAY_MIN`/`MAX` now
  space requests as they always claimed to. Scans are slower when archive.org
  is slow; `SCRAPE_DELAY_MIN=0 SCRAPE_DELAY_MAX=0` gives the old pace back.
- Five database migrations (21 to 25) run at start. The container runs with
  a read-only root filesystem and no capabilities; everything it writes is
  under `/data`.

**Archived pages are read in full, in their own encoding.** A scan kept only
the first network segment of each page: 1 to 36 % of a page of 40 KB to 1 MB,
the end of a page being where its contacts and legal mentions usually are.
Pages are now read to the end, connections are reused instead of one being
opened per page, and ISO-8859-1 or Windows-1252 pages keep their accents. A
scan out of time to read its pages is saved as partial instead of lost.

**A pause archive.org asks for holds every request, and outlives restarts.**
Pages already queued used to leave during a `Retry-After` or an open circuit
breaker; none does now, and a refusal on the capture index, its following
pages or a favicon stops requests as a refusal on a page does. The server
reads the incident log at start, so a restart picks the pause and the reduced
rate up where they were. The command line and the server take turns on
archive.org: on one machine, one WayTrace talks to it at a time (except a
container and its host, which share no lock). A quick scan
reads its 500 pages, no longer the instance's ceiling of 3000.

**A hostile archived page can no longer stall a scan.** Forty-three patterns
took quadratic, cubic or exponential time on crafted text: 32 KB of a
repeated tag froze extraction for twelve seconds, a page of 123 bytes for
more than a minute and a half. All are linear now, a test keeps them so, and
a literal pre-filter skips the patterns a page cannot match: ordinary pages
are read two and a half to four times faster. A page that hits a size, count or time
limit says so in the report.

**Fewer false leaks, and leaks nothing used to catch.** Key templates, images
served from S3, browser versions and blog posts titled "Index of" no longer
rank as leaks; private keys, JDBC credentials, signed URLs and links to
`.env`, `.git` or database dumps do. A database password no longer reappears
unmasked as an email or in a comment, and the password of a URL is masked
everywhere. French phone numbers are read as written, seventeen more key
families are recognised, and seventeen categories that were all "Background"
now have a level.

**Twenty-two new kinds of findings, seventy in all.** Server code served as
text, logins in URLs, error pages and stack traces, server paths, links to
secret files, CMS plugins and JavaScript libraries with their versions,
third-party hosts and CSP sources, related domains, Microsoft 365 tenants,
Firebase and Supabase projects, cloud resource ids, affiliate ids, Gravatar
hashes, invitation links, shared documents, paste and file hosts, onion
addresses. Categories holding personal data (usernames, bank details,
messaging handles) stay off unless `PERSONAL_DATA_CATEGORIES=1`. Each category
is now declared in one place, from which the rest is generated.

**Every address the archive knows, dated, and what became of it.** A report
now lists every URL the capture index holds for the domain, documents and
files included, with its first and last capture, its answers over time, and
whether it is live, removed (with the capture that proves it), no longer
captured, or never answered. Obvious backups and configuration files are
flagged. It costs no request: the index was already downloaded, and a third to
half of it used to be thrown away. Two scans of a domain can be compared,
and each difference says whether the page was read again.

**A new interface.** Neutral graphite in dark and light, amber kept for the
main action, selection and focus, one set of buttons, fields and icons, and
the text of every theme meeting WCAG AA. The report opens on a summary (coverage,
highlights with leaks first, presence), one query bar, findings grouped by
level, a sortable table with each value's presence over time, a detail panel
and a timeline; highlights read in French as in English. Choosing a scan
offers three depths in pages and minutes, Standard by default, where the
recommended button used to start the longest scan. A running scan shows its
steps, the time each took, its findings as they come, and any pause
archive.org asked for. Fonts are served by your instance, not by Google.

**WayTrace runs from the command line.** `python -m waytrace scan example.com`
scans without the server and writes JSON Lines, JSON, CSV or a standalone HTML
page, with progress on stderr and exit statuses scripts can act on;
`preflight`, `export`, `list` and `categories` come with it. It uses the
server's settings, rate limits and pauses. The JSON Lines format gives every
finding the same keys, is also served at `/api/s/{id}/export.jsonl`, and
`docs/SCHEMA.md` documents every field of a report.

**Common Crawl as a second archive, off by default.** With
`COMMONCRAWL_ENABLED=true`, a scan can read Common Crawl instead of the Wayback
Machine, or both in one report: each capture counted once, dates spanning
both, each finding saying which archive saw it, and "Removed" still proven by
Wayback captures alone. Common Crawl gets its own slow limits and pauses, and
never slows archive.org down. Thanks to Magnus1990P, whose fork brought the
first Common Crawl support this one is built on.

**A web page can no longer drive your local instance.** Requests whose `Host`
is not the instance's are refused, as are changes sent by another site, the
request body limit counts what really arrives, and an exported HTML report
opens offline without contacting anyone, whatever an archived value holds.
Pages load faster: responses are compressed and unchanged files answer `304`.

**The report no longer hides what it found.** A category shows its rows
beyond the first 200, the search in the archived pages works on large scans,
and the open category, filter and tab live in the report's address, so a
reload or a shared link opens the same view.

**Unique outgoing domains have a line of their own.** The outgoing links
grouped by site, a toggle inside the category since 2.4 that readers did not
find, are now a line of the rail under "Outgoing links", in the table of the
rest of the report (state, span, first and last seen, links), kept in the
address (`out=domains`). "Copy column" copies the domains it shows, no longer
the links behind them, and a click on a site lists its links.

**The timeline compares the categories one ticks.** A box on each category
lane puts it in "Compared categories", side by side, as the 2.x activity view
composed them (at most eight, kept in the address as `cmp=`). The keyboard
shortcuts button says so in words again, and domains, dates and counts are
set in the interface's face: monospace is kept for extracted values and code.

Also: running the tests no longer contacts archive.org (the suite blocks any
connection that is not local), CI lints the code, tests Python 3.12 and 3.13
and builds and starts the Docker image, and `tools/capture` photographs every
screen of the interface offline, against a synthetic archive.

## v2.4.1

**A scan cut short keeps its most recent years.** Downloads started in date
order, so when a scan reached its time budget the pages left behind were
always the latest ones: a report could stop in 2008 for an archive that runs
to 2026, while its header showed the full range. They now start in an order
spread over the whole period, so a cut thins every year a little instead.
A finding's source link points at the earliest capture that carried it.

**A domain archive.org refuses is named as such.** The Wayback Machine
refuses some domains outright (x.com, reddit.com, twitter.com). That answer
was retried, then reported as a temporary archive.org problem; it is now
asked once, and the scope page says that trying again will not change it.
When the archive index does not answer, the scope page no longer shows the
raw error.

**Internationalised domains are accepted, and a refused input is
explained.** `café.fr` or `пример.рф` are converted to the punycode form
the archive indexes. A domain the server would refuse is explained on the
home page before scanning instead of ending in "Scan failed". `idna` is now
listed in `requirements.txt`; it was already installed through aiohttp.

**A scan stops asking for pages archive.org keeps cutting off.** On some
domains archive.org drops the connection on nearly every page, and each page
was tried four times anyway: 312 failed requests over 19 minutes for one
85-page report. The scan now stops after ten cut connections when they are at
least ten times as many as the pages downloaded. The report counts the pages
it gave up on apart from archive gaps.

Also: the French legal page is rewritten in plain French, on one column, and
changing page twice in quick succession no longer shows "Something went
wrong".

## v2.4.0

This release also carries the 2.2 series, which was never published on its
own. There is no public 2.3: that version only concerned the hosted service.

**Update if you run your own instance: an archived path could run code in
the page.** The scope page listed archived URL paths inside inline `onclick`
handlers, escaped for HTML but not for JavaScript. Anyone who got archive.org
to capture a path containing a quote could run script in the browser of
whoever opened the scope step for that domain and unticked the path. Such
values are now written as real JavaScript string literals (`jsArg()`), and
`esc()` escapes quotes too. A password embedded in a JWT was also printed in
clear in the report; it is masked now.

**"Disappeared" claimed removals nobody had seen.** Every value whose last
sighting came before the scan's last month was called disappeared: on a test
scan, 34 values out of 46, among them a mailbox still on its page two months
before the end, a page that had simply not been archived again. A value is
now marked **Removed** only when every page that carried it was archived
again later and read without it. The tabs read *Seen in* and *Not seen in*
the scan's last month, which is what the archive actually shows, and a scan
made before this release never shows "Removed".

**Scans keep what they did.** A scan that reaches its time limit keeps the
pages it downloaded instead of ending empty. Cancelling a running scan stops
its downloads and frees its slot; a scan deleted while running no longer
comes back when it ends; a scan that keeps taking the process down is no
longer restarted on every boot. Each page's HTML is dropped as soon as it is
extracted, so a long scan no longer holds all its raw HTML until the end. The page search covers
the whole period and says when its index is partial.

**Extraction is more precise, and finds what it had lost.** No more
lookalike domains counted as the target, SVG path data read as internal IPs,
"Read More" or an agency name taken for a person, a link to someone else's
WordPress making the target WordPress, or a regex pinning a worker for
minutes on a long digit run. Recovered: wildcard and CDN-origin subdomains,
numeric and hyphenated mailboxes, internal IPs after a script variable,
people named before their role, stock Joomla and "powered by Drupal" sites,
Google keys used for Gemini ranked as leaks.

**The report filter searches the whole report.** It used to search the open
category only and answer "nothing matches" while thirty values matched
elsewhere; the rail now counts matches per category. Five categories
(support chat, email marketing, payment, mobile apps, CDN accounts) rendered
rows with a count and no value, and now show it. The period slider no longer
drops the drag after one step, a shortened value always ends with an
ellipsis, outgoing links can be listed one row per linked site, and keyboard
focus stays where it was put.

**Typing something that is not a website says so before scanning.** About
200 platforms (webmail, social networks, chat apps, link shorteners, very
large sites, hosting platforms, archives) get one sentence explaining what
their archive can and cannot tell you, with a way to scan anyway. A site
hosted on a platform, such as `name.github.io`, goes through as usual.

**A first scan is one click.** The scope page opens on the recommended
settings, with the details behind Customise, and the estimate is a range
with the number of scans waiting ahead.

**Self-hosted Docker now reads `.env`.** The README says to copy
`.env.example` to `.env`, but neither compose file passed it to the
container, so every setting written there was silently ignored. Both
compose files load it now, optionally, so `docker compose up` without one
still starts.

Also: a changelog page and a version badge with the three main changes of
the release, French names for the five newer categories, and a few strings
that stayed in English in the French interface.

## v2.1.0

**Ten highlight types announced a count and named nothing.** `_add` drops
falsy entries from its values list, and the callers built that list with
`item.get("value")`. Ten of the categories reaching it keep their value
somewhere else: favicons under `url`, internal IPs under `ip`, trackers under
`id`, endpoints and directory listings under `path`, JWTs under `token`,
crypto addresses under `address`, verification tags under `verification_id`,
JS URLs under `url`, social profiles under `url`. Every one collapsed to an
empty list, so a report said "2 favicon change(s) detected" and named neither.
The map of where a category keeps its value already existed, for the CSV
export, in another file. Two callers knowing the same thing separately is what
let them disagree, so there is now one `item_value` and both go through it.

**The version on the wordmark is set in the site's sans.** A small green
number in a fixed-width face next to a logo is the one detail that made the
header look machine-made. It reads `v2.1` in the faint text tone: the "v"
carries the meaning, so the colour no longer has to.

**The favicon drops its background square.** The rounded square boxed the mark
in at every size and kept it inside its own padding, which a 16 px icon cannot
afford. The viewBox crops to the ink. Because the square was also guaranteeing
contrast, the light stroke now flips dark on a light browser tab, which only
an SVG can do; the PNG and .ico variants keep their square on purpose.

**Three settings behind one paintbrush become three buttons.** Mode, palette
and language shared one icon that opened a menu, so changing the language
meant guessing that a paintbrush also held languages. Each has its own control
now, and each label states what the click does. History moves to the account
menu where the other pages live, and stays in the bar in the build that has no
account menu to hold it.

**A bug report says who sent it and what they were doing.** It used to arrive
as "From: <an IP address>", which names nobody and reads like a signed-in user
whose email failed to resolve. The mail now distinguishes the two, parses the
user agent into a browser and a system, and carries what the page knew: view,
domain, language, theme, viewport, timezone, version, and the last five
JavaScript errors it threw. The url_id of an open scan stays out of it: it is
the credential for that scan.

**The generated public tree shipped a test suite that would not collect.** A
test for a hosted-only endpoint had never been added to the server-only list,
and it aborted collection rather than failing, taking the whole suite with it.
Anyone who cloned the repository and ran pytest saw two errors and no tests.

**Smaller:** the Cancel buttons in both dialogs were unstyled native controls,
because `.btn-ghost` was referenced in the markup and defined nowhere; a
button must now carry at least one class the stylesheet actually draws.
"Public data only" leaves the footer, where it repeated the Wayback Machine
link beside it. Two dead selectors removed.

## v2.0.2

**A scan could crash on a domain with a hidden form field.** The highlight for
those fields listed the values of the Adsense block above it, a variable pasted
by mistake when values= was added to sixteen call sites in one pass. When
Adsense had matched, the highlight named the wrong findings; when it had not,
the name was never bound and the whole scan failed with an UnboundLocalError.
Any domain carrying a hidden input and no Adsense publisher ID was affected.

Found on a real scan rather than by reading the code.
The guard now compares, for every highlight, the variable its values= reads
against the variable its own block is built from, and refuses a name that
belongs to a different block.

## v2.0.1

**You can suggest a feature, next to the bug button.** Same shape as reporting
a bug, minus everything a suggestion has no business carrying: no screenshot,
no page URL, no user agent. Just what you wrote and the account you wrote it
from. Suggestions are read in the operator panel rather than mailed, because a
burst of them must not burn the sending quota the sign-in links depend on.

The guardrails, in the order they stop something going wrong: sign-in required,
which is the only filter an anonymous flood cannot walk around and which also
attaches a reply address; three per account per hour, since a suggestion is
never urgent; two thousand characters, cut on the server and not merely on the
form; a whole-service ceiling per day, so many accounts at once still cannot
fill the disk overnight; and no attachment of any kind, because every
attachment is a payload path.

**The bug report dialog was sending the scan's credential.** It attached
`location.href` verbatim, and on a report page that address contains the
url_id, which is the key to that scan. It now sends the page address with the
identifier masked, and says so in the dialog instead of the vague "the current
page is captured automatically". Its two buttons also had the hierarchy
backwards, with Cancel looking stronger than Send, and five of its strings were
never translated because they live in an inline script the language sweep never
looked at.

## v2.0.0

A full redesign of every screen, followed by an audit that used the product
instead of reading it. Most of what follows was found by opening a downloaded
export, printing a report, pressing the documented keys, or reading the
payload a share link returns.

**The report is the thing this product makes, so it was rebuilt around that.**
Categories are ordered by consequence, taken from the findings themselves,
while each value carries a factual label (`secret key`, `public key`) and
never a verdict. The presence filter became tabs carrying their own counts.
The header stopped repeating the numbers already in the summary, and stopped
announcing 43 categories when there are 48. A scan that fails now says why,
on the page you open to ask.

**Downloading a report gave you a file that was not a report.** The frontend
had been split into three files, so a downloaded copy fetched a stylesheet and
a script that were not there: it opened on the home page, unstyled, with no
scan on it. Everything is inlined now. The file works offline, opens in your
language, and no longer offers eleven actions that need a server it does not
have.

**Printing a report produced a blank page.** The print rules named classes from
a scan view that no longer existed, so the domain, the counts and every
extracted value came out white on white. Paper has its own palette now, one
column, no controls, and the timeline keeps its bars.

**A CSV cell could run as a formula in your spreadsheet.** Everything WayTrace
exports was written by someone else and archived years ago, and a cell opening
with `=`, `+`, `-` or `@` executes on open. Both writers now neutralise it.
That includes international phone numbers and `@handles`, which is why the
behaviour is documented next to the endpoint.

**A share link revealed where the scan was run from.** The API serialised the
whole database row: it stripped the account id by name and left the IP address
beside it, and the HTML export carried the row untouched into whatever file you
sent on. Both go through an allowlist now, so a column added later cannot leak
by default.

**And the link was invited into search engines.** robots.txt still said
`Allow: /s/` from the days of the public feed, the reverse proxy served its own
contradicting copy, and the access log redacted only half of the URL shapes. A
scan URL is the credential; none of that is true any more.

**The whole interface now answers in your language.** A scan in progress, a
scan refused, a scan that failed, and every sign-in error were written in
English by the server and printed as they arrived. The report itself ignored
the language switch entirely: not one category label changed. It relabels in
place now, keeping your open category, your filter and your tab.

**Accessibility.** The report had no heading at all, so a screen reader had no
structure to navigate. It has one, the views sit in a main landmark, and a
skip link reaches it on the first Tab. Two dialogs claimed the rest of the page
was inert while letting Tab walk straight out; they hold focus now, Escape
closes them, and focus goes back where it came from.

**Self-hosting.** The settings page had an unlabelled theme option and a
control column sitting at three different alignments. The production config
example listed nine keys that did nothing, seven of them under a heading
claiming to tune archive.org politeness, while the governor that actually does
had no entry. The public repository also shipped a test suite with three
failures; it does not any more.

**Guards.** Every defect above had passing tests, because they asserted on a
substring instead of the artefact. Nineteen new test files check the artefact:
they open the exported file, print the report under every palette, press the
documented keys, read what a French visitor actually sees, and walk the backend
for messages nobody translated. They were mutation-tested, which found one that
passed while the thing it guarded was broken.

## v1.9.1

- **A rejected address no longer disappears into silence.** When a mailbox refuses our mail, the provider stops delivering to it and says nothing. Five addresses had been in that state for months, one of them a real account created with a mistyped address that was told, every time, that a confirmation email was on its way. Bounces and complaints now come back into WayTrace: the sign-in page says the address rejected our messages instead of promising a link, the signup flow stops claiming a confirmation was sent, and the account still works so nobody is locked out by a typo they can fix.
- **You can reply to a WayTrace email.** Messages carry a reply address, which they never did. Answering one now reaches a person.
- **Admin: accounts stop looking inactive when they are not.** The scan count was read from the table that gets purged after the retention window, so any account that had scanned more than two weeks earlier showed zero. It now reads the usage record, which is kept, and shows the date of the last scan next to the count.
- **Admin: a new Delivery view** lists every address that can no longer be reached, why, and since when, including addresses with no account. A permanent bounce and a spam complaint are shown as what they are, because one means the address does not exist and the other means somebody asked to be left alone.
- **Admin: the ban button is no longer offered on the proxy gateway address.** Roughly a third of scans are recorded under it, so banning it would have blocked a large share of real traffic in one click.

## v1.9.0

- **Your scans stay yours.** A finished scan was reused across accounts: submitting a domain someone else had scanned in the last 14 days returned their report, and the interface presented it as a fast result. For people investigating live targets that disclosed both the findings and the fact that the domain was being looked at. Deduplication now only ever matches your own scans, and the same applies to attaching to a scan already running. A self-hosted instance, which has no accounts, is unaffected.
- **Reports say how much they cover.** A scan that ran out of its download budget looked exactly like a complete one, because the "snapshots analysed" figure counted the captures selected, not the captures actually fetched. Roughly four scans in ten were affected. Reports now show the captures processed against the captures selected, with one line explaining when the budget ran out first, and the scan record carries the truncation as a fact you can query.
- **Failures say why.** A failed scan used to record nothing at all, so the cause lived only in container logs that a rebuild erased. Each failure now names its reason, and the message tells you which one it was: archive.org not returning the snapshot index in time (what happens on very large domains), returning an unusable index, or rate-limiting the server.
- **A deploy no longer costs the diagnostics.** The application log and the archive.org index cache lived inside the container image, so every rebuild destroyed the log history and threw away a cache that exists to keep load off archive.org. Both now sit with the database, in the directory a deployment keeps. Log retention follows scan retention, because those lines name the domains that were scanned.
- **Fewer copies of your scan links.** The scan address is a capability: whoever has it can read the report. It was written in full into the web server's access log and into the application's own request log. The proxy now redacts it and the duplicate request log is off, while the traffic data needed to understand a spike is untouched, and kept far longer than the previous 24 hours.
- **Knowing what is deployed.** `/api/health` reports the exact commit and build time of the running image.
- **Five new extraction categories, 43 to 48.** Live-chat and helpdesk widgets, marketing and CRM embeds, payment and commerce stacks, linked mobile apps, and media/content CDN accounts. Each one exposes the third-party account identifier, which is scoped to the operator rather than to the site: the same identifier on another domain means the same owner behind both.

## v1.8.2

- **First-run setup for self-hosted instances.** On first launch a skippable wizard configures the instance name, default theme, operator identity, and default extraction categories. Everything stays editable afterwards in Settings, and a "Run setup again" button reopens it.
- **Honest per-instance identity.** Each instance generates a stable random id folded into the archive.org User-Agent, with an optional operator contact, so instances are attributed individually instead of all sharing one project-wide identity. This is attribution, not evasion: the identity never rotates and still names WayTrace.
- **Default extraction categories.** Pick which of the 43 categories an instance runs by default (empty runs all), turning an instance into a focused scanner, with a per-scan override in the advanced step to narrow or restore categories for a single scan.
- **Instance branding.** An instance name shows in the header and page title, and a default theme is applied before first paint (no flash) when the browser has no saved choice.
- All of the above is self-host only; the hosted service is unchanged.

## v1.8.1

- **Settings panel trimmed for self-hosting.** Two settings that only make sense for a public multi-user service behind a proxy have been removed from the panel: the per-client-IP scan limit (an abuse net) and the "trust Cloudflare headers" toggle. A single-user self-hosted install has no use for either.
- **Legal page rewritten.** Clearer plain-language terms with an explicit acceptance clause (using WayTrace means accepting these terms and the Internet Archive's Terms of Use, which govern the source data), a stronger "as is" disclaimer and limitation of liability, and sole-responsibility wording. The permitted-use list now names journalism, investigation and academic research. Contact for abuse and removal updated. Fixed the "Back to WayTrace" button, whose label was accent-on-accent (invisible) and vertically off-centre.

## v1.8.0

- **Rewritten documentation.** The README (English and French) has been rebuilt from scratch to match the software as it is today: 43 extraction categories, the real API surface, the self-hosted Settings panel, no accounts, and corrected defaults throughout. This release marks the 1.8 line, gathering everything since 1.7.2 into one coherent version.
- **Fully bilingual interface.** Around 55 interface strings that still showed in English regardless of the chosen language, notifications, confirmations, the 404 page, the export drawer and the guided-scan intro, are now translated in both English and French.

## v1.7.9

- **Upgrades don't break on an old `.env`.** WayTrace now ignores unknown settings in your `.env` instead of refusing to start, so a variable left over from a previous release never blocks a boot.
- **Fewer dead knobs.** Removed nine settings that were defined but never did anything (an old delay-based rate limiter, superseded by the adaptive archive.org governor), so the configuration is only settings that actually matter.

## v1.7.8

- **The Settings panel is fully bilingual and safer to use.** Every label, description, unit and control is translated in both languages. Nothing is applied until you click a **Save** button that appears next to a setting when you change it, so a value is never committed by accident.
- **One-click restart.** The few settings that need a restart now offer a **Restart now** button: the server restarts itself, the page waits for it to come back, and reloads. Works the same however you run WayTrace.
- **Keep scans forever.** Scan retention accepts an **infinite (∞)** option, so a self-hosted install can keep every scan indefinitely.
- **Steadier navbar.** Switching between English and French no longer nudges the top menu around.

## v1.7.7

- **Self-hosting is simpler.** The self-hosted build has no accounts and needs none: it now carries a first-class **Settings** entry in the navbar (the panel that tunes every scan and archive.org option), instead of a discreet footer link. Copy that assumed a hosted account or service has been reworked so nothing on a local install talks about signing in, a hosted snapshot ceiling, or a feed that no longer exists.

## v1.7.6

- **A scan can't be deleted by accident anymore.** In the scan history, the delete cross now turns into an explicit "Delete / Keep" choice in place, so it takes a deliberate second click, not one stray tap, to remove a scan.
- **Precise timing on the history page.** Each scan now shows exactly when it started, to the second, and how long it took to run.

## v1.7.5

- **The public feed is gone.** Almost every scan was kept private, so the feed sat empty and was already dropped from the homepage. The last of it is now removed: no more "publish to the feed" option anywhere, no publish endpoint. Your scans are yours.
- **Sharing by link stays on the hosted service**, where handing someone a scan URL is the point. On a self-hosted install the copy-link button is gone, since every scan is already in your local history; opening a scan by its link still works everywhere.
- **A real selector for categories.** On a finished scan, the selected category in the left rail is now outlined all the way around instead of wearing a single thick orange edge.

## v1.7.4

- **A configuration panel for self-hosters.** New Configuration page (linked from the homepage footer): every scan and archive.org setting of your install, editable from the UI and applied live, no restart, no `.env` editing. Settings are grouped by pipeline stage (archive.org politeness, snapshot selection, scans and queue, advanced), each with its description, unit and recommended value. Changes persist in the local database and survive restarts; every setting has a reset, plus a global "back to safe values" button. Nothing is capped beyond technical validity, but each sensitive setting shows a risk zone: orange is aggressive, red carries a real chance archive.org blocks your IP. Your machine, your rules. The hosted service keeps its limits locked.
- **A new quantity lever.** `SNAPSHOT_CAP_MULTIPLIER` scales how many snapshots a scan selects, on top of the depth presets.
- **The hero button now opens your scan history** instead of the example report.

## v1.7.3

- **The homepage shows the service breathing.** The latest-scans feed in the hero gives way to a live status panel: service state, scans running right now, queue depth, and how many scans ran over the last seven days.
- **Paste anything.** The scan input now accepts full URLs: scheme, path, query, port and credentials are stripped away and only the domain is kept, instead of rejecting the paste.
- **Self-hosting works out of the box.** The manual quick start (venv + uvicorn) no longer crashes on first run: the `.env` at the project root is loaded wherever you start uvicorn from, and the database now defaults to `waytrace.db` at the project root instead of Docker's `/data` path. Docker setups are unchanged.
- **Polish.** Focus rings follow each field's own corner radius, with the hero pill and navbar search sharing the same accent treatment; the recent-scans feed keeps a single card per domain, so re-scanning never shows a duplicate; the service can surface a short informational notice when something is worth announcing.

## v1.7.2

- **Make WayTrace yours.** New Appearance page (in the profile menu, or via the themes link in the footer): 20 hand-tuned themes, each with a dark and a light face, from classics like Truffe, Encre or Brume to full-mood palettes inspired by beloved editor colorschemes (Retro, Fjord, Vampire, Tokyo, Pastel, Estampe, Solaire...). A custom palette lets you pick a background and an accent per mode; the rest of the interface is derived automatically. Signed in, the theme is saved to your account and follows you across devices; otherwise it sticks to the browser.
- **Cleaner right edge.** The export and detail drawers no longer bleed their shadow into the page while parked off-screen, and the scrollbar now blends into the page and follows the active theme.
- **Fewer throwaway sign-ups.** The disposable-email blocklist grew by ~50 domains: the temp-mail.org rotating pool (lovadio.com and friends) and the current generation of temp-mail services.

## v1.7.1

- **New look.** The dark theme trades its olive-tinted gray for a deep truffle brown, and the light theme becomes a cool porcelain white; two deliberately contrasting moods instead of one warm scheme stretched both ways.

## v1.7.0

- **The scan queue survives a restart.** Queued and running scans are now persisted, so a redeploy or a crash no longer drops them: on restart they are re-queued under the same link, and a scan that was mid-run simply starts over. Finished scans were already saved; this closes the gap for the ones still in flight.
- **Same domain, one scan.** When a domain is already being scanned, a second request for it joins that run instead of launching a duplicate, so simultaneous interest in one domain doesn't double the load on archive.org. "Scan more" still forces a fresh, denser scan.
- **A single status line for how the service is doing.** One banner now reports the state from a single endpoint: a high-traffic notice when scans are queuing up, the archive.org health (slow / paused) as before, and a maintenance notice if the service becomes unreachable. A brief hiccup no longer reads as an outage.
- **Lighter homepage.** The recent-scans feed shows the six most recent published scans instead of twenty.
- **Reliability.** The schema migration is now idempotent, so a deploy interrupted mid-migration can't wedge the app on its next boot; the SQLite worker shuts down cleanly (no hung `docker stop`); and a scan cancelled at the instant it starts is honoured instead of running to completion anyway.

## v1.6.2

- **Fresh UI after every deploy.** `index.html`, `styles.css` and `app.js` are now served with `Cache-Control: no-cache`: browsers revalidate on each load (cheap 304 when unchanged) instead of heuristically keeping a stale copy for days after a release.

## v1.6.1

- **Quieter notes.** The colored left-border callout style is retired everywhere (legal note, scan-setup intro, error banner, admin alerts): notes are now uniform quiet cards, and the scan-setup intro reads as plain page copy so the setup cards stand out.
- **Copy.** WayTrace now describes itself as an OSINT recon tool through the Wayback Machine (page title, social metadata, PWA manifest, legal page in both languages).

## v1.6.0

- **Redesigned report, two views.** The results page is rebuilt around how an investigation actually reads:
  - **Categories (default):** a rail lists all 43 categories (found first with counts, empty ones collapsed but present for scope transparency). You open one at a time; it shows its full findings *and* its own activity: when each value appeared and disappeared, plus a dated change feed. "Show all" flattens every found category.
  - **Activity:** tick categories *and* individual pivots (a subdomain, tracker, favicon, person) to compose a shared timeline; each becomes a lane, and the axis always spans exactly what's shown. Pivots derive from the ticked categories and are searchable. Includes the favicon-evolution gallery and a global change feed.
- **Neutral, provenance-first findings.** No more "importance" editorialising (the severity stats bar, filter, per-row dot, and the radial Pivots graph are gone). Every finding shows *when* it was first/last seen, *how often*, and the *archived source page*, so you judge. Values are fully shown and copyable (per-value with a confirmation, or whole column); CSV export carries the source, not a severity verdict.
- **Live scan.** Extraction now overlaps downloading (pages are extracted as they arrive) and runs off the event loop, so the server stays responsive and findings fill in on the loading page while the scan runs. The loading page shows four honest phases and real progress.
- **Don't re-scan a domain you already have.** A completed scan is reused for **14 days** instead of re-scanning (which would re-hammer archive.org); "Scan more" forces a fresh one. Anti-block hardened further: a hard IP-refusal now bails out immediately instead of draining hundreds of doomed requests.
- **Read the result at a glance, then narrow it.** A summary strip states the shape of the scan up front (findings, categories touched of 43, pages, date range) and lets you filter every view to what is **still present** today versus what has **disappeared** from the live site - so the "gone" findings, often the most interesting, are one click away. Any finding also expands, on request, to show the other findings captured on the *same* archived page (co-occurrence), without changing that a click still copies the value.
- **Better search & a11y.** Full-text page search no longer breaks on punctuation (emails, URLs, hyphens). Keyboard focus is visible on the search box and Scan button, and every control in the report (category rail, pivots, view toggles, filters) is reachable and operable by keyboard; the recent-scans feed distinguishes an error from an empty result; the sign-in dialog traps focus and closes on Escape.
- **Wayback Machine credited** with its official logo on the homepage and loading view.

## v1.5.0

- **Rate ceiling pinned below the refusal point.** The adaptive governor's ceiling drops from 150 to **80 req/min** (starting at 75): after a dense scan measured archive.org refusing TCP connections once the self-tuned rate crept to ~105/min, the governor can no longer climb into that zone. The floor/burst behaviour is unchanged.
- **Escalating hard-block cooldown.** A connection refusal used to pause scanning for a flat 30 minutes - far too long for what is usually a temporary, rate-based reject that clears in seconds. The pause is now **2 minutes on a first/isolated refusal** and only doubles (capped at 30 min) when refusals recur back-to-back within 15 minutes, i.e. the signature of a real block. Refusals are now logged at WARNING (were invisible at the default log level).
- **One scan at a time.** The public queue runs a **single scan at a time** with a **15-deep** waiting queue and **one in-flight scan per client**, so aggregate archive.org load stays minimal and no single user can stack scans.
- **UX.** The scan-progress spinner no longer stutters (its animation was restarting on every status poll). The alarming red "blocked" banner is gone - the count of pages archive.org rate-limited is folded into the neutral scan-summary line instead.

## v1.3.0

- **Self-governing archive.org request rate.** A process-wide governor bounds every archive.org call (page scrape, CDX enumeration, favicon) to both a shared request rate and a shared concurrency limit, so no number of parallel scans or users can burst past archive.org's tolerance. The rate is not a fixed guess: it **adapts** (AIMD, like TCP congestion control) - it starts conservative, creeps up while responses stay clean, and halves the instant archive.org refuses a connection, staying within a safe floor/ceiling. This keeps the server IP from being throttled or blocked.
- **Connection-refusal handling.** A hard IP block (TCP connection refused) is detected distinctly from ordinary throttling: the breaker trips fast, holds a long cooldown, does not retry (retrying only deepens a block), and a scan already running aborts gracefully instead of grinding. Intermittent throttling (some connections dropped, others served) is now caught too. A scan curtailed this way is shown honestly rather than being miscounted as archive gaps.
- **Leaner codebase.** Removed a large tranche of dead front-end code (the retired collect/v1 UI: comparison view, old history table, legacy pollers) and its orphaned CSS, and dropped the unused v1 database tables from the schema (with a migration that removes them from existing installs).
- **UX.** Loading skeletons on the scan view (no blank flash on a deep link), a bilingual archive.org status banner, and a handful of filled-in translation gaps.

## v1.2.0

- **Full-text search over scanned page content.** Search any word across a scan's archived pages (not only the extracted pivots), with highlighted excerpts and links to the Wayback capture. Accent-insensitive; the index is kept per-scan and purged on the 7-day retention.
- **Single scan pipeline.** Removed a dead, divergent second pipeline (collect/analyze) that duplicated CDX/scraping/extraction; the public scan flow is now the only path. This also removed unauthenticated legacy endpoints (IDOR).
- **Security hardening.** Fixed a catastrophic ReDoS in the S3 bucket regex; made client-IP detection spoof-resistant (trust the reverse-proxy header, not client-forgeable ones); reject selected snapshots that aren't on the scanned domain; refuse to start a production instance with the default secret.
- **Reliability.** Reworked the scraper to back off on archive.org connection-level throttling (not only HTTP 429) and report a per-outcome breakdown, so large scans no longer fail silently.
- **Accessibility & UI.** WCAG-AA text contrast, keyboard-operable favicon tiles, and the Google favicon fallback removed (it leaked the investigated domain to Google - the tool now contacts only archive.org).
- **Codebase.** The single-file frontend is split into cacheable `index.html` + `styles.css` + `app.js`.

## v1.1.0

Public release folding in the RETEX round 2 work (shipped to the hosted beta first).

### Behaviour
- Scans are now private by default. The "Publish to the public feed" box is unchecked; a scan stays private unless the user explicitly ticks it.
- Scans can be deleted. Each row in My scans has a delete button that removes the scan permanently (cancels it if still running, hard-deletes the persisted row, drops it from the public feed). A running scan that is deleted can no longer resurrect itself when it finishes.
- "Scan more" button on the results page reopens the scope tuner for the same domain so a light scan can be extended to a denser one, reusing the recent CDX enumeration (cached ~6h) instead of restarting from zero.

### Classification
- Facebook is recognised on both `facebook.com` and the `fb.com` shortener, and a Facebook URL can no longer land in Named persons (URL-shaped values are rejected there).
- Social links found among Outgoing links (Facebook, Pinterest, YouTube, ...) now also appear under Social profiles and are de-duplicated: a social profile is listed once, under Social profiles, not repeated in Outgoing links.

### Favicons
- Each favicon now carries an MD5 and SHA-256 of its bytes (fetched best-effort from archive.org, capped and breaker-gated). The hashes are shown on hover in the favicon gallery and are copyable, for pivoting identical icons across hosts via Shodan/Censys.

### Advertising & tracker IDs
- Ad and tracker identifiers keep their exact prefix and show a platform chip in the findings table. Recognized patterns:
  - Google AdSense publisher, `ca-pub-` + 10-16 digits (Ad IDs)
  - Google AdMob app publisher, `ca-app-pub-` + 10-16 digits (Ad IDs)
  - AdSense ad slot, `data-ad-slot="<digits>"` (Ad IDs)
  - Universal Analytics, `UA-XXXXXXX-N` (Analytics & trackers)
  - Google Analytics 4, `G-XXXXXXXXXX` (Analytics & trackers)
  - Google Tag Manager, `GTM-XXXXXXX` (Analytics & trackers)
  - Google Ads / AdWords, `AW-XXXXXXXXX` (Analytics & trackers)
  - Meta / Facebook Pixel, `fbq('init', '<id>')` (Analytics & trackers)
  - Hotjar, Mixpanel, Yandex Metrica (Analytics & trackers)
  - GA4, UA, GTM, Hotjar, Matomo, Mixpanel, Segment, Yandex Metrica, Plausible, Fathom also carry a dedicated pivot URL (Analytics IDs)

### Fixes
- Launch scan button no longer becomes inert after a first successful scan. It was left disabled after navigating to the result and never re-enabled when returning to the scope view; it is now reset on entry and via a try/finally on every exit path.
- CDX pagination no longer stops early on large domains. The per-page success path reset the wrong counter, so non-consecutive transient errors accumulated and cut pagination short, silently dropping snapshots.
- Both snapshot-dedup pipelines now use the same normalized path key, so results are reproducible regardless of which pipeline runs.
- `/robots.txt` returns a real robots response instead of a binary icon when the static file is missing.
- Version is exposed at `/api/health` and in the site footer, with a short note explaining the public GitHub repo, the hosted test build, and the beta.

### Housekeeping
- Removed dead code (`JobResponse`, `startPublicScan`, unused settings, orphan CSS) and two hardcoded/untranslated UI strings.

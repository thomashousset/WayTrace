# The WayTrace archive (`.waytrace`)

A finished scan in one file: to keep it past `SCAN_RETENTION_DAYS`, or to hand
it to somebody who opens it in their own WayTrace with every view of the report.
Nothing is asked of archive.org, neither to write the file nor to open it.

The file is **not encrypted** and nothing in it is masked that the report shows.
It holds the secrets and the personal data the scan found, and the text of the
pages. Whoever has it can read all of it, with WayTrace or without:

```bash
gzip -dc example.waytrace | jq -c 'select(.record == "findings") | .items[]'
```

## Writing one, opening one

| | Write | Open |
|---|---|---|
| Interface | Report, Export, "WayTrace archive…" | My scans, "Open a file" |
| Command line | `python -m waytrace export <url_id> -o example.waytrace` | `python -m waytrace import example.waytrace` |
| HTTP | `GET /api/s/{url_id}/export.waytrace` | `POST /api/import`, the file as the body |

An imported scan gets a new id. It is then a scan like the others: kept for
`SCAN_RETENTION_DAYS` from the day it is imported, deleted the same way. Its
dates stay those of the scan. Three things set it apart, for as long as it
exists:

- the report, the lists, the comparison and the values shared by the scans say
  that it was imported (`meta.imported`);
- it is never handed back to somebody who asks for a scan of the domain, nor
  shown as the example scan of an instance;
- the highlights, the totals and the outline of the site are worked out again
  from the findings, by the version that opens the file.

`SCAN_IMPORT_ENABLED=0` turns the import off. It is always off where
`CONFIG_PANEL_ENABLED=0`.

## What an archive proves

Nothing about the scan. The checksum tells that a file is the one that was
written; anybody can write a file, with a checksum that is right. To know that
the file you open is the one a colleague saved, compare the checksum shown when
it was saved with the one in the scan details of the imported report, by another way than the one
the file came by. Whether what it says is true is checked on the captures it
links to.

## The file

JSON Lines (UTF-8, one object per line, each line ended by `\n`) compressed with
gzip, in a single member. Every line has a `record`, and the records come in
this order. A scan with many findings, captures or addresses has several lines
of these records.

| `record` | How many | Fields |
|---|---|---|
| `waytrace-archive` | one, first | `format` (`3`; a file of format `2`, written before `appeared_after`, or `1` is still read), `written_by` (the version of WayTrace), `exported_at`, `domain`, `created_at`, `completed_at`, `imported` (the scan was itself read from a file) |
| `meta` | one | `meta`: what the scan says of itself, as in [SCHEMA.md](SCHEMA.md#meta), without what is worked out at import (`total_findings`, `strata`, `pages_indexed`, `imported`) and without `urls`, unless there is no inventory |
| `captures` | any | `rows`: the captures read, `[timestamp, url, address or null]`, in the order of their dates. The findings number them from 1 across all the lines |
| `findings` | any | `category`, `items`: the findings, with the fields of [SCHEMA.md](SCHEMA.md#fields-of-every-finding), in the order of the report |
| `inventory` | one, or none | `summary`: the totals of the URL inventory ([API.md](API.md#metaurls)); `reads`, `notes`: whether the scan recorded these |
| `addresses` | any | `rows`: the addresses, as lists: `COLUMNS` in `services/url_inventory.py` gives the order |
| `reads` | any | `rows`: `[address, latest capture downloaded, latest one read to its end or null]` |
| `notes` | any | `rows`: `[address, notes]`, what the comparison of two captures has to know: `[timestamp, what]` (`challenge`, `outage`, `shell`, `truncated`, `empty`, `file`) or `[timestamp, "same", timestamp, url or null]` |
| `page` | 600 at most | `timestamp`, `url`, `text`: the text of a page |
| `icon` | 16 at most | `n` (the `image` of the favicons that show it), `type`, `data` in base64 |
| `totals` | one | `counts`: how many `captures`, `findings`, `addresses`, `pages` and `icons` there are (`null` for captures or addresses the scan never recorded); `left_out`: values that could not be written |
| `end` | one, last | `sha256`: of all the lines before this one, uncompressed, their `\n` included. This is the checksum shown |

Not in the file: the id of the scan, which opens it and can delete it, the
address it was asked from, the account it belongs to, its options, the pages
kept on disk. A scan that failed has no archive, nor does the sample report:
every instance has it, and its data is invented.

### The case file

The states and notes of the reader, and what they decided of the cards, stay in their browser. The page can add those
of the domain to the file it saves, when its box is ticked; it is not by
default. They are then in a second gzip member after the first, whose header has
an extra field `WT` with the value `waytrace-case`: one line,
`{"record": "case", "data": {"v": 1, "e": {...}, "l": {...}}}`, `l` being the pairs of findings the
reader put together (`1`) or apart (`-1`), when there are any. A finding is named
there by a fingerprint of its category and value; the notes are in clear.

The page takes this part off before it sends the file to the server, and offers
to add it to the case file of the browser, where nothing is replaced. The
command line and the API do not read it (`case_ignored`). It is not covered by
the checksum.

## What is refused

A file is imported whole or not at all. Refused with a `422`, `detail.error`
being:

| Code | Why |
|---|---|
| `not_an_archive` | Not gzip, or not the first record of an archive |
| `older_format`, `newer_format` | `format` is not `1`, `2` or `3`. A change that an earlier version could not read raises it; a version reads the formats before its own |
| `damaged` | Cut short, changed, a wrong checksum or wrong totals, something after the end |
| `too_large` | Past a limit below |
| `unknown_category` | A category of findings this version does not have |
| `invalid` | Anything else that no scan writes. `detail.where` names the line and the field, never the value |

Every field is checked: unknown ones are refused, dates must exist and lie
between 1980 and today, the proof of a value must be an address of
web.archive.org or index.commoncrawl.org, a capture a finding names by its
number (`pages`, `proof`, `appeared_after`) must be one of the file's, a link
must be `http` or `https`, the address of an entry must be that of its URLs, an
icon must be a PNG, GIF, JPEG, WebP or ICO of 2048 pixels a side at most, by its
own bytes, and have the fingerprint its finding gives.

| Limit | |
|---|---|
| The file | 50 MB |
| What it expands to | 200 MB, 64 of findings |
| A line; lines | 4 MB; 20 000 |
| Captures, findings; addresses | 200 000 each; 250 000 |
| Time to read it | 60 seconds |

One file is imported at a time (`409`, `import_busy`, meanwhile). A scan that
would go past these limits is not written as an archive (`409`,
`not_archivable`).

Categories that collect personal data are left out of an imported scan where
`PERSONAL_DATA_CATEGORIES` is off, and the report says which.

"""Names of people written in the text of a page, with the reason to read them.

The other signals (meta tags, bylines, JSON-LD) are those of a blog. The sites
an archive holds name people in other ways: a committee in a table, a legal
notice ("Directrice de la publication : ..."), a "Geschäftsführer", the cards
of a team page, a civility, a mailbox that spells the name. Each way below is
a reason; a phrase that only looks like a name is never kept.

  civility   "Mme Chantal Desmoulières", "Herr Dr. ...", "D. Joaquín ..."
  role       "Trésorier : Hervé Quillon", "Owners: ... and ..."
  table      the column headed Name, Nom, Nombre, beside a column that is
             about people (function, telephone, e-mail)
  card       a heading followed by a function ("CEO", "Rechtsanwältin"), or
             an element whose class says it is a member's name
  comment    whoever signs a comment, when the page marks it as one
  author     the text of a link to an author's page
  data       the "name" beside a "jobTitle" in the JSON of a script
  sender     "Petr Koudelka <petr@x.org>"
  mailbox    a name whose words are those of an address of the page

``context`` says which. A dead person a school or a street is named after
passes for a living one, unless the place is said just before ("rue du Dr Jean
Roux").
"""
from __future__ import annotations

import json
import re

from .names_in_text import _FIRMS, LOW, NAME, UP, _GLUED, as_name, fold, names
from .page_text import holds, page_text
from .prefilter import lowered

# ---------------------------------------------------------------------------
# What stands beside a name
# ---------------------------------------------------------------------------

_CIVILITY_RE = re.compile(
    rf"(?:(?:M\.|MM\.|D\.|Mr\.?|Mrs\.?|Ms\.?|Mme\.?|Mlle\.?|Monsieur|Madame|Mademoiselle|Ma[îi]tre|Me|Dr\.?|Dre|Prof\.?|Herrn?|Frau"
    rf"|D[ªa]\.?|Dña\.?|Doña|Sr\.|Sra\.|RAin|RA) (?:Dr\. |Prof\. |Dipl\.-?\w{{0,5}}\.? ?){{0,2}})({NAME})")
# "rue du Dr Jean Roux" names a street.
_NAMES_A_PLACE_RE = re.compile(
    r"\b(?:rue|avenue|av\.|boulevard|bd|place|square|all[ée]e|impasse|chemin|quai|[ée]cole|coll[èe]ge|lyc[ée]e|h[ôo]pital"
    r"|clinique|salle|stade|gymnase|calle|avenida|plaza|paseo|street|prix|troph[ée]e|fondation)\s{1,2}(?:du |de la |de |des |del )?$",
    re.IGNORECASE)
# "John D. Rockefeller": an initial, not "Don".
_INITIAL_RE = re.compile(rf"[{UP}][{LOW}]+ $")
# "Me" is a lawyer in French and a pronoun in English.
_FRENCH_LAWYER_RE = re.compile(r"\b(?:avocat|notaire|huissier|barreau|cabinet)", re.IGNORECASE)

_ROLE_WORDS = r"""
    accountant|administrad(?:or|ora)|administrat(?:eur|rice)|alcalde(?:sa)?|adjointe?|analyst|animat(?:eur|rice)|ansprechpartner(?:in)?
    |architecte?|arquitect[oa]|artisan|assistante?|associée?|associate|attorney|auteure?|autrice|avocate?|abogad[oa]|bibliothécaire
    |board member|cadre|captain|ceo|cfo|chair(?:man|woman|person)?|chairwoman|chargée? d[e']|chef(?:fe)?(?: d[e'])?|chief|cio|clerk|cmo|co-?fondat(?:eur|rice)
    |co-?founder|coach|collabora(?:teur|trice)|commercial(?:e)?|comptable|concejal(?:a|es)?|conseill[eè]re?|consultante?|contable
    |coo|coordinat(?:eur|rice|or)|counsel|cto|curator|dean|delegado|dentist(?:e)?|designer|developer|développeu(?:r|se)|direct(?:eur|rice|or|ora)
    |doctor|editor|engineer|enseignante?|entwickler(?:in)?|fachanw[aä]lt(?:in)?|fondat(?:eur|rice)|fotograf(?:in)?|founder|fundador(?:a)?
    |gérante?s?|gerente|geschäftsf[üu]hr(?:er|erin|ung)|geschäftsleit(?:er|ung)|gesellschafter(?:in)?|graphiste|head of|ing[ée]nieure?|inhaber(?:in)?
    |instructor|jefe|jefa|journaliste?|jugendleiter(?:in)?|juriste?|kassenwart(?:in)?|kassierer(?:in)?|kontakt|lawyer|lecturer|leiter(?:in)?
    |maire|manager|médecin|member of|membre du|musicien(?:ne)?|notaire|notar(?:in)?|officer|owners?|partner|photograph(?:e|er)|pr[ée]sidente?
    |principal|producer|professeure?|professor(?:in)?|propietari[oa]|propriétaire|publisher|r[ée]dact(?:eur|rice)|r[ée]alisat(?:eur|rice)
    |rechtsanw[aä]lt(?:in)?|repr[ée]sentante?|représentée? par|researcher|responsable|sachbearbeiter(?:in)?|salesperson|schatzmeister(?:in)?|schriftführer(?:in)?
    |scientist|secretari[oa]|secr[ée]taire|secretary|sekretär(?:in)?|soci[oa]|speaker|specialist|steuerberater(?:in)?|supervisor|teacher
    |technicien(?:ne)?|tesorer[oa]|treasurer|tr[ée]sori[eè]re?|verantwortlich(?:er|e)?|vertreten durch|vice-?pr[ée]sidente?|vicepresident[ea]|vocal(?:es)?|vorsitzende[r]?
    |vorstand|vp|webdesigner|webmaster|webmestre
"""
_ROLES = "".join(line.strip() for line in _ROLE_WORDS.splitlines())
# A line that gives a function: it is among its first words.
_FUNCTION_LINE_RE = re.compile(rf"[^\w\n]{{0,5}}(?:[\w'’.\-]{{1,20}}[ ,&/]{{1,3}}){{0,3}}(?:{_ROLES})(?!\w)", re.IGNORECASE)
# "Responsable informatique : Bastien Cazalbou"; the name may be on the next
# line or in the next cell. What stands between the function and the colon is
# short and holds no sentence.
_ROLE_BEFORE_RE = re.compile(rf"(?<!\w)(?:{_ROLES})(?!\w)[^:\n\t.;]{{0,50}}$", re.IGNORECASE)
_COLON_RE = re.compile(r":[ \n\t]{0,3}(?=[^\W\d_a-z])")
_AFTER_COLON_RE = re.compile(rf"(?:(?:M\.|Mr\.?|Mme|Mlle|Mrs\.?|Ms\.?|Me|Dr\.?|Herr|Frau|D\.|D[ªa]\.?|Dña\.?) )?({NAME})")
_NEXT_NAME_RE = re.compile(rf"(?:, | et | and | und | y | & | - )(?:(?:M\.|Mr\.?|Mme|Dr\.?|Herr|Frau|D\.|Dña\.?) )?({NAME})")

# A column of names is one of people when another column says so.
_NAME_COLUMNS = frozenset("nom name noms names nombre nominativo naam ansprechpartner nachname lastname surname apellidos".split())
_NAME_PHRASES = frozenset(("nom prenom", "prenom nom", "nom et prenom", "prenom et nom", "full name", "last name", "nombre y apellidos",
                           "nom, prenom", "name, first name", "name, vorname", "vorname name", "vor- und nachname"))
_FIRST_COLUMNS = frozenset(("prenom", "first name", "firstname", "vorname", "prenoms", "given name"))
_PEOPLE_COLUMNS_RE = re.compile(
    r"^(?:fonction|role|r[oô]le|title|titre|poste|position|job|cargo|funktion|bureau|office|room|t[eé]l|phone|telefon|tel[eé]fono|mobile?|portable"
    r"|fax|gsm|handy|extension|ext|mail|e-?mail|courriel|correo|department|service|departamento|abteilung|grade|qualit[eé]|mandat)", re.IGNORECASE)

# The class or id of an element that holds people: team, elementor-team-member...
_PEOPLE_CLASS_RE = re.compile(
    r"(?:^|[\s_\-])(?:team|teams|equipe|staff|members?|speakers?|people|persons?|trainers?|mitarbeiter|equipo|orateurs?|intervenants?|board"
    r"|collaborateurs?|coaches|instructors?|authors?|experts?)(?=$|[\s_\-])", re.IGNORECASE)
_NAME_CLASS_SELECTOR = ('[class*="member__name"], [class*="member-name"], [class*="team-name"], [class*="staff-name"], '
                        '[class*="speaker-name"], [class*="person-name"], [class*="people-name"], [class*="profile-name"]')
_PEOPLE_WORDS = ("team", "equipe", "staff", "member", "speaker", "people", "person", "trainer", "mitarbeiter", "equipo", "orateur",
                 "intervenant", "board", "collaborateur", "coach", "instructor", "author", "expert")

# "Petr Koudelka <petr@x.org>": the sender of a message, on screen or in a comment.
_SENDER_RE = re.compile(r"(?:<|&lt;) ?[\w.%+\-]{1,64}(?:@| at )[\w.\-]{3,100} ?(?:>|&gt;)")
_NAME_AT_THE_END_RE = re.compile(rf"(?<![\w@.\-'’/])({NAME})[\"']? ?$")

# The colon after a function, and a civility after it.
_FIELD_RE = re.compile(r"[^\n:|,.;(–—\-]{0,40}:\s{0,3}")
_CIVILITY_AFTER_RE = re.compile(r"(?:M\.|Mr\.?|Mme|Mlle|Mrs\.?|Ms\.?|Me|Dr\.?|Herr|Frau|D\.|D[ªa]\.?|Dña\.?) ")
# The line of a job offer: the heading is a place or a trade.
_JOB_AD_RE = re.compile(r"\b(?:[HF]/[HF](?:/[NX])?|CDI|CDD|full[ -]time|part[ -]time|m/w/d)\b", re.IGNORECASE)
# A legal form after a name: a company, "Cerámicas Olivares S.L.". It ends the
# name: "Hans Müller, AG Stuttgart" is a court, "Jean Dupont, SAS Acme" another
# company.
_FIRM_AFTER_RE = re.compile(
    r",? (?:S\.? ?L\.?(?: ?U\.?)?|S\.? ?A\.?(?: ?S\.?)?(?: ?U\.?)?|S\.? ?A\.? ?R\.? ?L\.?|S\.? ?r\.? ?l\.?|GmbH|AG|Ltd|LLC|Inc"
    rf"|B\.? ?V\.?|N\.? ?V\.?)(?!\w)(?!(?-i: ?[{UP}]))", re.IGNORECASE)

MAX_NAMES = 2_000         # of one page, whatever it holds


def _line(text: str, at: int) -> str:
    """The first line with something on it from ``at``, 120 characters at most."""
    for line in text[at:at + 160].split("\n"):
        if line.strip():
            return line[:120]
    return ""


def _by_civility(text: str):
    lawyer = None
    for m in _CIVILITY_RE.finditer(text):
        before = text[max(0, m.start() - 1):m.start()]
        if before.isalnum() or before in _GLUED:
            continue
        title = text[m.start():m.start() + 3]
        if title.startswith("Me "):
            if lawyer is None:
                lawyer = bool(_FRENCH_LAWYER_RE.search(text))
            if not lawyer:
                continue
        before = text[max(0, m.start() - 40):m.start()]
        if title[:2] in ("M.", "D.") and _INITIAL_RE.search(before):
            continue
        if _NAMES_A_PLACE_RE.search(before):
            continue
        yield m.group(1)


def _by_role(text: str):
    # From each colon a capital follows, back to the function.
    for m in _COLON_RE.finditer(text):
        if not _ROLE_BEFORE_RE.search(text[max(0, m.start() - 80):m.start()]):
            continue
        name = _AFTER_COLON_RE.match(text, m.end())
        for _ in range(8):
            if name is None or _FIRM_AFTER_RE.match(text, name.end()):
                break
            yield name.group(1)
            name = _NEXT_NAME_RE.match(text, name.end())


def _names_somebody_else(line: str, at: int) -> bool:
    """After the function, a colon and somebody else: "Responsable : M. Durand",
    "Responsable : Jean Durand", "Responsable: Cerámicas Olivares S.L.". A
    number, an address, "Tél.", "Droit social" or "Région Ouest" leave the
    heading in place."""
    field = _FIELD_RE.match(line, at)
    if field is None:
        return False
    if _CIVILITY_AFTER_RE.match(line, field.end()):
        return True
    name = _AFTER_COLON_RE.match(line, field.end())
    return name is not None and bool(
        as_name(name.group(1)) or fold(name.group(1).split()[-1]) in _FIRMS or _FIRM_AFTER_RE.match(line, name.end()))


def _column(cell: str) -> str:
    return " ".join(fold(cell).replace("&", "et").replace("/", " ").strip(" .:*").split())


def _in_table(rows: list[list[str]]):
    for at, row in enumerate(rows[:3]):
        heads = [_column(c) for c in row]
        names = [i for i, h in enumerate(heads) if h in _NAME_COLUMNS or h in _NAME_PHRASES]
        if not names or not any(_PEOPLE_COLUMNS_RE.match(h) for i, h in enumerate(heads) if i != names[0]):
            continue
        column = names[0]
        first = next((i for i, h in enumerate(heads) if h in _FIRST_COLUMNS), None)
        for cells in rows[at + 1:]:
            if len(cells) <= max(column, first or 0):
                continue
            cell = cells[column].split("\n")[0].strip()
            if first is not None and first != column:
                cell = f"{cells[first].strip()} {cell}"
            elif cell.count(",") == 1:
                last, given = (p.strip() for p in cell.split(","))
                # "Strickland, Eleanor", but not "Eleanor Strickland, PhD".
                cell = f"{given} {last}" if as_name(f"{given} {last}") and " " not in last else last
            yield cell
        return


def _on_a_card(ctx, page):
    text = page.text
    for start, end in page.headings:
        if end - start > 80:
            continue
        said = text[start:end].strip().split("\n")[0]
        # "Matthias Grünwald, LL.M."
        name = as_name(said.split(",")[0].split(" - ")[0].split(" – ")[0])
        line = _line(text, end)
        function = _FUNCTION_LINE_RE.match(line) if name else None
        if function and not _names_somebody_else(line, function.end()) and not _JOB_AD_RE.search(line):
            yield name
    low = lowered(ctx.raw_text)
    if holds(low, ("-name", "_name")) and holds(low, ("member", "team", "staff", "speaker", "person", "people", "profile")):
        for node in ctx.tree.css(_NAME_CLASS_SELECTOR):
            yield " ".join((node.text(separator=" ") or "")[:120].split())
    if holds(low, _PEOPLE_WORDS):
        for node in ctx.tree.css("h2, h3, h4, h5"):
            above = node.parent
            for _ in range(3):
                if above is None or above.tag in ("body", "html"):
                    break
                marks = above.attributes
                if _PEOPLE_CLASS_RE.search(f"{marks.get('class') or ''} {marks.get('id') or ''}"[:300]):
                    yield " ".join((node.text(separator=" ") or "")[:120].split()).split(",")[0]
                    break
                above = above.parent


def _signed(ctx):
    low = lowered(ctx.raw_text)
    if "<cite" in low and "comment" in low:
        for node in ctx.tree.css('[id^="comment"] cite, [class*="comment"] cite'):
            yield " ".join((node.text(separator=" ") or "")[:80].split())


def _authors(ctx):
    if holds(lowered(ctx.raw_text), ("/author/", "/auteur/", "/autor/", "/autore/")):
        for node in ctx.tree.css('a[href*="/author/"], a[href*="/auteur/"], a[href*="/autor/"], a[href*="/autore/"]'):
            yield " ".join((node.text(separator=" ") or "")[:80].split())


def _in_data(ctx):
    low = lowered(ctx.raw_text)
    if "application/json" not in low or not holds(low, ("jobtitle", "job_title", "firstname", "first_name", "givenname", "given_name")):
        return
    for node in ctx.tree.css('script[type="application/json"]'):
        try:
            stack = [json.loads(node.text() or "")]
        except (ValueError, RecursionError):
            continue
        while stack:
            value = stack.pop()
            if isinstance(value, list):
                stack.extend(reversed(value))
            elif isinstance(value, dict):
                stack.extend(reversed([v for v in value.values() if isinstance(v, (dict, list))]))
                keys = {k.lower().replace("_", ""): v for k, v in value.items() if isinstance(k, str) and isinstance(v, str)}
                given = keys.get("firstname") or keys.get("givenname")
                family = keys.get("lastname") or keys.get("familyname") or keys.get("surname")
                if given and family:
                    yield f"{given} {family}"
                elif "jobtitle" in keys and keys.get("name"):
                    yield keys["name"]


def _senders(text: str):
    for m in _SENDER_RE.finditer(text):
        name = _NAME_AT_THE_END_RE.search(text[max(0, m.start() - 90):m.start()])
        if name:
            yield name.group(1)


def _spelt_by_a_mailbox(text: str, emails):
    """Names of the text whose words are those of an address of the page:
    "Bernardin Kolb" and bernardin.kolb@, "Eleanor Strickland" and estrickland@."""
    boxes = {re.sub(r"[^a-z]", "", fold(e.partition("@")[0])) for e in emails}
    boxes = {b for b in boxes if 5 <= len(b) <= 40}
    if not boxes:
        return
    for phrase in names(text):
        words = phrase.split()
        plain = [re.sub(r"[^a-z]", "", fold(w)) for w in words]
        for i in range(len(words) - 1):
            one, two = plain[i], plain[i + 1]
            if len(one) < 2 or len(two) < 4:
                continue
            if {one + two, one[0] + two, two + one, two + one[0]} & boxes:
                yield f"{words[i]} {words[i + 1]}"


def persons_in_text(ctx):
    """``(name, reason)`` for each person the text of the page names, once."""
    page = page_text(ctx)
    text = page.text
    ways = (
        ("civility", _by_civility(text)), ("role", _by_role(text)),
        ("table", (cell for rows in page.tables for cell in _in_table(rows))),
        ("card", _on_a_card(ctx, page)), ("comment", _signed(ctx)), ("author", _authors(ctx)), ("data", _in_data(ctx)),
        ("sender", (name for where in (text, ctx.raw_text) for name in _senders(where))),
        ("mailbox", _spelt_by_a_mailbox(text, ctx.cache.get("emails") or ())),
    )
    seen: list[frozenset] = []
    known: set[frozenset] = set()
    for reason, phrases in ways:
        for phrase in phrases:
            name = as_name(phrase)
            if not name:
                continue
            words = frozenset(fold(name).split())
            if words in known or (reason == "mailbox" and any(words < other for other in seen)):
                continue
            known.add(words)
            seen.append(words)
            yield name, reason
            if len(seen) >= MAX_NAMES:
                return

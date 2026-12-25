"""What the name of a file says about it: a leak, a lead, or nothing.

A report used to call a leak any document whose name held "clients",
"export", "private" or "sauvegarde", and any archive at all: a brochure
(``plaquette-clients.pdf``), a backup guide, a press kit, the installer of
the site's own software. And it missed ``liste-mots-de-passe.pdf``. The name
is read here as words, not as text, and three things are told apart:

* a strong word (passwords, credentials, confidential, pentest), or a
  convincing pair (a list, an export or a spreadsheet, of customers, pupils
  or staff): LEAK;
* a telling word on its own (payroll, internal, medical, a bank statement):
  PIVOT, a name to check, not a finding;
* the vocabulary of what is published on purpose (guide, brochure, terms,
  template, press kit) takes a level off, or everything: ``guide-mots-de-
  passe.pdf`` is advice, not a password list.

An archive counts when it is named for a backup, a database or the site
itself. Words are compared without accents or case, in French and English,
and for the strong words and the lists in the other common languages of
Europe.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from urllib.parse import unquote

_CAMEL_RE = re.compile(r"(?<=[a-z])(?=[A-Z])")
_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_DIGITS_RE = re.compile(r"\d+")
# A version number in a file name: a release of some software.
_VERSION_RE = re.compile(r"(?:^|[_\-v])\d{1,4}\.\d{1,4}(?:\.\d{1,6}){0,2}(?=[_\-.]|$)", re.IGNORECASE)
# Longer names are read up to here.
_MAX_NAME_CHARS = 300

ARCHIVE_RE = re.compile(r"\.(?:zip|tar|tgz|gz|bz2|xz|7z|rar)$", re.IGNORECASE)
_EXTENSIONS_RE = re.compile(r"(?:\.[A-Za-z0-9]{1,5}){1,2}$")
# A file made of rows: named for people, it is a list of them.
_ROWS_RE = re.compile(r"\.(?:csv|tsv|xlsx?|ods|mdb|accdb)$", re.IGNORECASE)
# The dump of a database, whatever it is called and wherever it sits.
DATABASE_DUMP_RE = re.compile(r"\.(?:sql|dump|dmp)(?:\.(?:zip|gz|bz2|xz|7z))?$", re.IGNORECASE)

# Folders of a site that hold labels, press material and downloads: what is
# there is published on purpose.
_PUBLIC_FOLDERS = frozenset("""
    tag tags category categories categorie etiquette etiquettes etiqueta etiquetas categoria schlagwort kategorie
    thema themen topic topics sujet sujets rubrique author
    press presse prensa stampa imprensa pers pressemitteilungen newsroom mediakit medias media
    download downloads telechargement telechargements telecharger descargas descarga scarica
    release releases dist themes theme plugins plugin modules drivers pilotes treiber firmware sdk
""".split())
_LABEL_FOLDERS = frozenset("""
    tag tags category categories categorie etiquette etiquettes etiqueta etiquetas categoria schlagwort kategorie
    thema themen topic topics sujet sujets rubrique author
""".split())

# A word alone that says enough.
_STRONG_WORDS = frozenset("""
    motdepasse motsdepasse mdp password passwords passwd pwd identifiants confidentiel confidentielle confidentiels
    confidentielles credentials credential logins confidential pentest
    kennwort kennworte kennworter kennwoerter zugangsdaten vertraulich
    contrasena contrasenas credenciales confidencial confidenciales
    credenziali riservato riservata riservati riservate
    senha senhas credenciais confidenciais
    wachtwoord wachtwoorden inloggegevens vertrouwelijk vertrouwelijke
    hasla poufne losenord konfidentiell konfidentiellt adgangskode adgangskoder adgangskoden passord fortrolig fortroligt
    salasana salasanat luottamuksellinen hesla duverne
""".split())
# Those a whole folder is named for.
_CONFIDENTIAL_WORDS = frozenset("""
    confidentiel confidentielle confidentiels confidentielles confidential vertraulich confidencial confidenciales
    riservato riservata riservati vertrouwelijk poufne konfidentiell fortrolig
""".split())
# German writes the list in the same word (Passwortliste, Kennwortübersicht).
_STRONG_PREFIXES = ("passwort", "passwoert", "kennwort", "zugangsdaten", "wachtwoord", "losenord")
# Words that only say it together, next to each other, small words left out.
_STRONG_PAIRS = frozenset({
    ("mot", "passe"), ("mots", "passe"), ("code", "acces"), ("codes", "acces"), ("palavra", "passe"),
    ("palavras", "passe"), ("claves", "acceso"), ("codigos", "acceso"), ("codici", "accesso"),
    ("test", "intrusion"), ("tests", "intrusion"), ("penetration", "test"), ("access", "codes"),
    ("login", "details"), ("login", "list"), ("liste", "nominative"), ("listes", "nominatives"), ("etat", "nominatif"),
})
_SMALL_WORDS = frozenset("de des du d la le les l of the von der di del dei da do das dos van para per a et and".split())

# What makes a file a list of something.
_LIST_WORDS = frozenset("""
    liste listes listing fichier fichiers export exports extraction extract base bdd annuaire registre repertoire
    list lists database db
    datei verzeichnis listado listados lista listas base fichero exportacion elenco elenchi esportazione
    lijst bestand exportacao planilha
""".split())
# Who the list is of. Members, contacts and candidates are listed in public
# all the time (a board, a jury): for them only an export is a leak.
_PEOPLE = frozenset("""
    clients adherents eleves etudiants abonnes patients salaries employes donateurs utilisateurs locataires assures
    beneficiaires personnel
    customers students users employees subscribers donors pupils tenants clientele
    kunden mitarbeiter schuler schueler patienten benutzer
    clientes alumnos empleados pacientes usuarios abonados
    clienti dipendenti studenti utenti pazienti alunni
    klanten leerlingen medewerkers gebruikers
    alunos funcionarios utentes
    klienci klientow kunder ansatte
""".split())
_SOFT_PEOPLE = frozenset("""
    membres contacts inscrits participants candidats prospects
    members contact registrants candidates leads
    mitglieder kontakte socios miembros contactos soci membri contatti leden membros contatos
""".split())
_EXPORT_WORDS = frozenset("export exports extraction extract base bdd database exportacion esportazione exportacao".split())
# "fichier-client", "client-list": the singular counts right next to the list.
_SINGULAR_PEOPLE = frozenset("client adherent eleve etudiant abonne salarie customer student user employee subscriber patient donor".split())
_LIST_BEFORE = frozenset("liste listing fichier base bdd export extraction".split())
_LIST_AFTER = frozenset("list database db export exports data records".split())
# The same, run together: listeclients.xls, Kundenliste, klantenlijst.
_RUN_TOGETHER_RE = re.compile(
    r"(?:listes?|fichiers?|export|base|listado|lista|elenco)(?:des?)?"
    r"(?:clients?|adherents?|eleves?|etudiants?|abonnes?|patients?|salaries?|employes?|clientes|alumnos|clienti|soci)"
    r"|(?:customer|client|student|user|employee|patient|subscriber)s?(?:list|export|database)"
    r"|(?:kunden|mitglieder|mitarbeiter|schueler|schuler|patienten|adress)(?:liste|listen|daten|datei|export)"
    r"|(?:klanten|leden|leerlingen|medewerkers)(?:lijst|bestand|export)"
    r"|(?:kund|medlems|kunde)(?:lista|liste)")

# A telling name: worth opening, not a finding.
_TELLING_WORDS = frozenset("""
    backup backups sauvegarde sauvegardes dump dumps export exports salaire salaires paie paies clients interne internes
    internal private prive privee prives privees rib ribs cv codir comex licenciement licenciements medical medicale
    passeport passeports passport passports audit audits eleves adherents
    payroll salary salaries payslip payslips invoices layoff layoffs restricted
    gehalt gehalter gehaelter intern interner internes lohn vertrag nominas nomina interno interna internos stipendi
    buste salari salarissen
""".split())
# As a folder, some of them only name a section of the site.
_TELLING_FOLDERS = _TELLING_WORDS - {"clients", "export", "exports", "audit", "audits", "cv", "medical"}
_TELLING_PAIRS = frozenset({
    ("contrat", "travail"), ("releve", "bancaire"), ("releves", "bancaires"), ("carte", "identite"),
    ("bank", "statement"), ("bank", "statements"), ("bank", "details"), ("employment", "contract"),
    ("fiche", "paie"), ("fiches", "paie"), ("bulletin", "salaire"), ("bulletins", "salaire"),
    ("not", "public"), ("not", "publish"), ("ne", "publier"), ("ne", "diffuser"),
})

# The vocabulary of what is published on purpose.
_PUBLIC_WORDS = frozenset("""
    guide guides guia guida leitfaden handleiding manuel manual handbuch handbook tutoriel tutorial tuto notice
    politique policy policies politica politicas richtlinie richtlinien charte charter reglement regolamento reglamento
    conseils conseil tips astuces bonnes pratiques best practices comment how howto why pourquoi
    securise securises securiser seguras segura sicher sichere sicheres secure strong fort forts robuste robustes
    reset oublie oublies forgot forgotten lost perdu vergessen olvidada dimenticata vergeten
    changer changement change changing modifier reinitialiser reinitialisation renouvellement
    formulaire form forms formular formulario modulo demande request antrag solicitud
    modele modeles template templates vorlage plantilla modello exemple exemples example sample specimen muster beispiel
    affiche poster infographie infographic presentation prasentation formation training cours course atelier workshop webinar
    gestionnaire faq article brochure brochures plaquette plaquettes flyer depliant prospectus catalogue catalog katalog
    catalogo magazine journal newsletter bulletin livret fascicule cahier certificat questionnaire
    cgv cgu conditions condizioni condiciones agb terms agreement nda warranty garantie
    temoignages temoignage testimonials satisfaction satisfaits satisfeitos satisfechos zufriedenheit enquete survey
    success stories story references reference referenzen referencias referenze etude study case cas avis review reviews
    tarif tarifs prix price prices pricing preis preise preisliste precios prezzi listino offre offres offer offers
    klantenservice kundenservice kundenmagazin voorwaarden informativa privacy
    label hire banking equity tuition lessons spa camping hotel label party parties event events
    fourniture fournitures materiel horaire horaires planning calendrier menu menus inscription inscriptions
    admis admitidos laureats resultats results explicative explicatif debutant beginner memoria
    press presse kit media logo logos photo photos galerie gallery icon icons font fonts image images
""".split())
# In the name of an archive: a release of some software.
_RELEASE_WORDS = frozenset("""
    theme themes plugin plugins module modules driver drivers pilote pilotes treiber setup install installer update
    patch sdk client connector library lib src source sources tool tools toolkit toolbox asset assets
""".split())

# What an archive is named for when it is a copy of the site or of its data.
_BACKUP_WORDS = frozenset("""
    backup backups bak bkp dump dumps sql mysql mysqldump bdd db database databases sauvegarde sauvegardes save
    www wwwroot site website web prod production preprod public htdocs httpdocs publichtml webroot wordpress wp ftp
    sicherung datensicherung respaldo salvataggio reservekopie zapasowa full old
""".split())
_BACKUP_PAIRS = frozenset({
    ("copie", "site"), ("copie", "base"), ("copia", "seguridad"), ("copias", "seguridad"), ("copia", "seguranca"),
    ("copia", "sicurezza"), ("kopia", "zapasowa"), ("archive", "site"), ("archives", "site"),
})
# Those that also name something else (web fonts, a full album, old songs):
# alone, or with a date; the first ones next to one more word, the name of
# the site (www-acme.zip), unless it is the plan of a building.
_SITE_WORDS = frozenset("www site website".split())
_WEAK_BACKUP_WORDS = _SITE_WORDS | frozenset("web full old public save wordpress wp production ftp".split())
_NOT_THE_SITE = frozenset("plan plans map maps".split())
_BACKUP_EXTRA_WORDS = frozenset("""
    copie copy archive archives complet complete final v new latest nouveau ancien ancienne last
    jan feb mar apr may jun jul aug sep oct nov dec fr com net org html php
    janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre
""".split())


def _plain(text: str) -> str:
    text = _CAMEL_RE.sub("-", unquote(text[:_MAX_NAME_CHARS]))
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower().replace("ß", "ss")


def words_of(text: str) -> list[str]:
    """The words of a name, in lowercase, without accents, digits or the
    small words between them: ``Liste_des-MotsDePasse2019`` is liste, mots,
    passe."""
    words = (_DIGITS_RE.sub("", w) for w in _SPLIT_RE.split(_plain(text)))
    return [w for w in words if w and w not in _SMALL_WORDS]


def _pairs(words: list[str]) -> set[tuple[str, str]]:
    return set(zip(words, words[1:]))


def _is_strong(words: list[str]) -> bool:
    return (any(w in _STRONG_WORDS or w.startswith(_STRONG_PREFIXES) for w in words)
            or bool(_pairs(words) & _STRONG_PAIRS))


def _is_people_list(words: list[str], folder: list[str], rows: bool) -> bool:
    found = set(words)
    if any(_RUN_TOGETHER_RE.fullmatch(w) for w in words):
        return True
    if found & _PEOPLE and (rows or set(folder) & _EXPORT_WORDS):
        return True
    if found & _SOFT_PEOPLE and found & _EXPORT_WORDS:
        return True
    # Next to each other: "liste-fournitures-eleves" lists the pens to buy.
    return any((a in _LIST_WORDS and b in _PEOPLE) or (a in _PEOPLE and b in _LIST_WORDS)
               or (a in _LIST_BEFORE and b in _SINGULAR_PEOPLE) or (a in _SINGULAR_PEOPLE and b in _LIST_AFTER)
               for a, b in _pairs(words))


def _split(path: str) -> tuple[list[str], str]:
    path = path.split("?", 1)[0].split("#", 1)[0]
    *folders, name = path.split("/")
    return [f for f in folders if f], name


@lru_cache(maxsize=4096)
def document_level(path: str) -> str | None:
    """The level the name of a document gives it: LEAK, PIVOT or None.
    ``path`` is its address, or the path of it."""
    folders, name = _split(path)
    rows = bool(_ROWS_RE.search(name))
    words = words_of(_EXTENSIONS_RE.sub("", name))
    around = [words_of(f) for f in folders[-3:]]
    parent = around[-1] if around else []
    published = bool(set(words) & _PUBLIC_WORDS)
    if _is_strong(words) or _is_people_list(words, parent, rows):
        return "PIVOT" if published else "LEAK"
    if published:
        return None
    if any(len(f) == 1 and f[0] in _CONFIDENTIAL_WORDS for f in around):
        return "LEAK"   # /confidentiel/plan.pdf
    if set(words) & _TELLING_WORDS or _pairs(words) & _TELLING_PAIRS:
        return "PIVOT"
    if any(set(f) & _TELLING_FOLDERS or _is_strong(f) for f in around) or (rows and set(parent) & _EXPORT_WORDS):
        return "PIVOT"
    return None


def is_sensitive_document(path: str) -> bool:
    """Whether a document counts among the sensitive files of a site: a leak
    by its name, or rows of data somebody exported (``export_orders.json``),
    not every "interne" or "audit" there is."""
    level = document_level(path)
    if level != "PIVOT":
        return level == "LEAK"
    _folders, name = _split(path)
    words = set(words_of(_EXTENSIONS_RE.sub("", name)))
    return not words & _PUBLIC_WORDS and (_ROWS_RE.search(name) is not None or bool(words & _EXPORT_WORDS))


@lru_cache(maxsize=4096)
def archive_level(path: str) -> str | None:
    """The same for an archive (.zip, .tar.gz...): LEAK when it is named for
    a backup, a database or the site, or as a document that would be one."""
    if DATABASE_DUMP_RE.search(path.split("?", 1)[0]):
        return "LEAK"
    folders, name = _split(path)
    stem = _EXTENSIONS_RE.sub("", name)
    words = words_of(stem)
    found = set(words)
    released = bool(_VERSION_RE.search(stem)) or bool(found & (_PUBLIC_WORDS | _RELEASE_WORDS))
    in_public = any(set(words_of(f)) & _PUBLIC_FOLDERS for f in folders)
    if not released and not in_public:
        if found & (_BACKUP_WORDS - _WEAK_BACKUP_WORDS) or _pairs(words) & _BACKUP_PAIRS:
            return "LEAK"
        others = found - _WEAK_BACKUP_WORDS - _BACKUP_EXTRA_WORDS
        if found & _WEAK_BACKUP_WORDS and (
                not others or (found & _SITE_WORDS and len(others) == 1 and not others & _NOT_THE_SITE)):
            return "LEAK"
        # /backup/2019-03.zip: the folder says what the archive is.
        if any(set(words_of(f)) & (_BACKUP_WORDS - _WEAK_BACKUP_WORDS) for f in folders):
            return "LEAK"
    level = document_level(path)
    return None if in_public and level != "LEAK" else level


def is_label(path: str) -> bool:
    """Whether a path is the page of a label (``/tag/backup/``,
    ``/category/sauvegarde/``): a word there names a subject of the blog."""
    folders, _name = _split(path.rstrip("/"))
    return any(set(words_of(f)) & _LABEL_FOLDERS for f in folders)

"""What a person's name looks like in a text, and what only looks like one.

A name has no shape of its own: "Marie Curie" and "Mentions Légales" are two
capitalised words. So nothing here says that a phrase is a name; it says that
it can be one, and persons_in_text.py asks for a reason beside it.
"""
from __future__ import annotations

import re
import unicodedata

# The Latin alphabet with all its letters (Dvořáková, Dąbrowski, Ștefania,
# Nguyễn): in these blocks capitals and small letters alternate, and × ÷ are
# neither.
_LATIN = [chr(c) for c in (*range(0xC0, 0x250), *range(0x1E00, 0x1F00))]
UP = "A-Z" + "".join(c for c in _LATIN if c.isupper())
LOW = "a-z" + "".join(c for c in _LATIN if c.islower())
# Gérard, VAUQUELIN, O'Neill, d'Aubrac, McGregor, Marie-Pierre, Delcroix-Morel.
_PIECE = rf"(?:[{UP}]['’])?[{UP}](?:[{LOW}]{{1,20}}(?:[{UP}][{LOW}]{{1,20}})?|[{UP}]{{1,20}})"
TOKEN = rf"(?:d['’])?{_PIECE}(?:-{_PIECE}){{0,2}}"
_PARTICLE = (r"(?:de la|de los|de las|van der|van den|van de|von der|DE LA|de|du|des|del|della|di|da|dos|das|do|van|von"
             r"|zu|zum|den|der|ten|ter|la|le|el|al|ben|bin|y|e|i|DE|DU|LE|LA|VAN|VON|Le|La|De|Du|Van|Von|El|Ben|Di|Da)")
# The first word of a name has no "d'" before it: a name starts on a capital,
# which lets the search jump from one to the next.
_FIRST = rf"[{UP}](?:['’][{UP}])?(?:[{LOW}]{{1,20}}(?:[{UP}][{LOW}]{{1,20}})?|[{UP}]{{1,20}})(?:-{_PIECE}){{0,2}}"
NAME = rf"{_FIRST}(?: [{UP}]\.)?(?: (?:{_PARTICLE} )?{TOKEN}){{1,3}}(?![\w@])"
# What is before it is looked at by names().
NAME_RE = re.compile(NAME)
_GLUED = frozenset("@.-'’/_")

# Before a name, and no part of it.
_TITLES = frozenset("""
    m mm mr mrs ms miss mme mlle monsieur madame mademoiselle maitre me dr dre drs pr prof professor professeur herr
    herrn frau sr sra srta don dona dna sir lord dame rev pere soeur frere rechtsanwalt rechtsanwaltin ra rain notar
    ingenieur dipl ing mag lic arq abg abogado abogada docteur doctor doctora
""".split())
# Those that, after a name, begin the next one: "Mme Jeanne Martin Dr Paul Roux".
_NEXT_TITLES = frozenset("mr mrs ms mme mlle dr drs prof herr frau monsieur madame mademoiselle".split())
# After a name, and no part of it.
_LETTERS = frozenset("bds md phd llm ll.m mba msc bsc ma ba jd esq jr sr ii iii iv cpa cfa dds dvm rn pe ceo cto cfo coo".split())

# Words of headings, menus, functions, places and organisations. A phrase that
# holds one is not a name. Words that are also names (Rose, Martin, Page,
# Marin) are left out: a reason beside the phrase decides for them.
_NOT_NAMES = frozenset("""
    grotesk freres fils cie associes
    a about accept access accessoires account accueil achat actif actualite actualites add address adjoint adjoints
    administrateur administration administrador administracion administrator adresse agence agency agenda ajouter aide
    all allgemeine alle alles amtsgericht an angebot angebote anfahrt anmelden annonces apache apres area arbeit
    arbeitsrecht archives article articles artikel artistique assemblee assistance associate association associe
    atelier aucun aujourd aviso avis avocat avocats axe ayuntamiento bank banque barreau bas beitrag besoin 
    bestellung bibliotheque bienvenue bienvenidos blog boissons bon bonjour book boulevard boutique budget bureau business
    button by calendar calle campagne carte cart catalogue categorie categories category center central centre
    centro cercle certification chaque charte checkout chief choisir city click clients client club code college
    collection comite comment commentaire commentaires comments commerce commercial commission communaute commune
    communication communications company comptabilite compte conditions conference confidentialite conseil conseiller conseillers
    construction consultant contact contacte contacto contactez content contenu cookie cookies copyright corporation
    council country cour cours cuisine culture current customer customers daten datenschutz date de dein demande
    departement department derniers design designer details developer developpement development cost value values table example examples note notes deutsch dezember dienst digital
    direction directeur directrice director directory division documentation documents domaine donnees download droit
    droits du due durable e ecole ecologie economie editeur edition editions education ein eine einfach election email
    emploi en engineer engineering englisch english enseignement entreprise entreprises entretien environnement equipe
    error erreur erste espace est et etat etudes europe europeen europeenne evenement evenements events exposition
    facebook fachanwalt fachanwaltin faq federation fermer fete finance finances find firma first folgen follow
    fonction fondation food foot formation formulaire forum foundation frais france francais francaise frankreich free
    fur galerie gallery garantie geschaft geschaftsbedingungen geschichte gesellschaft gestion get google grand grande
    group groupe guide haut head health hebergement hebergeur help hier histoire history hof hollandaise home
    homepage hopital horaires hosting hotel hours house how ihr ihre image images immobilier impressum in index
    industrie industrielle info informatik information informationen informations informatique informatica inicio
    inscription institut institute instituto insurance international internet investor invite jahr january jetzt
    jeunesse job jobs join journal juridique jury kaufen kategorie kategorien keine kontakt kunden la label laboratoire
    language last learn learning legal legales legende les lesen libertes librairie library lien liens
    lieu ligne linkedin links lire liste livraison livre livres log login logiciel loi loisirs london lycee machine
    magasin magazine mail main mairie maison management manager map marche marketing marque master media mediatheque
    medical mein member members membre membres mentions menu mercantil messages mi mitglied mitglieder mobile mode
    modele mon more motorsport mouvement municipal municipale musee museum music musique my nachricht nachrichten name
    national nationale nature navigation network new news newsletter next nicht no nom non nos note notes notre
    nous nouveau nouveaute nouveautes nouvelle nouvelles nuestra nuestro nuit number objet office offre offres online
    open order orders organisation organization our outils pages paiement panier paris parking partenaires partido
    partner partners password patrimoine payment pays personal personnel petite phone photo photos phrase plan
    plus poche point policy politique politica popular portal portfolio post posted poste posts preis preise premier
    premiere presentation president press presse prestations previous principal prive privacy prix pro processing
    product production products produit produits produkt produkte profil profile program programme programmes project
    projects projekt projekte projet projets promotion protection provence public publications publicidad qualite
    quality question questions quick rapport read realisations recherche recent recents recette recettes rechte
    recrutement rechtsanwalte redaction region regional register registered registro reglement reglamento reference
    references release renseignements report republique request research reseau reservation reserved resources
    responsable restaurant results retour review reviews right rights route rubrique rue russie safety saison
    sale sales salle sante save school schule science sciences scientific scientifique se search secretariat
    section securite security seite selection semaine senior series server service services session shipping shop
    shopping show sicherheit sie sign site sites sitemap social societe society software solution solutions sommaire
    spam special sport sports staff stage start startseite state station statut storage store stories street student
    students studio studios subscribe subscription suite suivant support sur syndicat system systeme tarif tarifs team
    technical technik technique techniques technologies technology teilen telefon telephone tel termine terms test the
    theatre theme themes this ticket tienda titre toggle top tour tourisme tous tout toute toutes training transport
    transports travail travaux trouver tweet twitter uber un und une union unis unite universite university unsere unser
    updates urbanisme us user utilisateur vacances vente ventes verein verkauf version versand vie video videos view
    ville villes visit visual vorstand vos votre voir vous voyage voyages warenkorb was we web webmaster website webseite
    weiter weitere welcome wer west what who why willkommen wir with word work working world wordpress you your youtube
    zahlung zone zum zur zuruck
    ausstellung sektion abteilung bezirk gemeinde landkreis stadt land sparkasse volksbank gmbh ag kg ug sarl sas sasu
    eurl sci sa sl slu ltd limited llc inc plc corp corporate bv nv spa srl
    lundi mardi mercredi jeudi vendredi samedi dimanche janvier fevrier avril juin juillet aout septembre octobre
    novembre decembre monday tuesday wednesday thursday friday saturday sunday february july august september october
    november december montag dienstag mittwoch donnerstag freitag samstag sonntag januar februar juni juli oktober lunes
    martes miercoles jueves viernes sabado enero febrero marzo mayo junio agosto septiembre octubre noviembre
    diciembre saint sainte santa san
    proteccion datos personales condiciones generales propiedad intelectual atencion cliente recursos humanos direccion
    equipo ressources humaines marches publics espaces verts affaires scolaires supply chain careers estate
    dejeuner suivante precedente ouest nord sud
""".split())
# Those four also start a name (San José, Santa Cruz): only before
# one word are they a place.
_PLACE_STARTS = frozenset(("saint", "sainte", "santa", "san"))


# What ends a phrase that is no name: the particle of a name cut off after it,
# and the words of a company ("Penguin Random House", "Acme Group").
_PARTICLES = frozenset("de du des la le les van von der den del di da y e et und and".split())
_FIRMS = frozenset("""
    house group groupe press editions publishing gmbh ag kg ug sarl sas sasu eurl sci sa sl slu ltd limited llc inc plc corp
    bv nv spa srl freres cie associes
""".split())
# Placeholders, and places whose words are also family names (Laura Hong).
_NOBODY = frozenset(("john doe", "jane doe", "max mustermann", "erika mustermann", "john smith", "lorem ipsum", "firstname lastname",
                     "hong kong", "rhone alpes"))


def fold(text: str) -> str:
    if text.isascii():
        return text.lower()
    plain = unicodedata.normalize("NFKD", text)
    return "".join(c for c in plain if not unicodedata.combining(c)).lower()


def person_key(name: str) -> str:
    """What two writings of one name share: the case, the accents, and the
    family name first when its capitals say that it is ("DESMOULIÈRES
    Chantal"). "Martin Pierre" and "Pierre Martin" stay two names."""
    words = name.replace("’", "'").split()
    capitals = [len(w) > 1 and (w[2:] if w[:2] in ("d'", "D'") else w).isupper() for w in words]
    n = capitals.index(False) if False in capitals else 0
    if n and not any(capitals[n:]):
        words = words[n:] + words[:n]
    return fold(" ".join(words))


def names(text: str):
    """Each phrase that has the shape of a name, not in the middle of a word."""
    for m in NAME_RE.finditer(text):
        before = text[m.start() - 1:m.start()] if m.start() else ""
        if not (before.isalnum() or before in _GLUED):
            yield m.group()


def as_name(text: str) -> str | None:
    """``text`` as a person's name, without its titles and degrees; None when
    it cannot be one."""
    words = text.replace("’", "'").split()
    while words and (fold(words[0]).strip(".") in _TITLES or fold(words[0]).split("-")[0].strip(".") in ("dipl", "mag")
                     or words[0].endswith("meister") or words[0].endswith("meisterin")):
        words.pop(0)
    while len(words) > 2:
        last = fold(words[-1])
        if last in _FIRMS:
            return None
        if not (last.strip(".") in _LETTERS or last in _NOT_NAMES or last in _NEXT_TITLES or last in _PARTICLES):
            break
        # "Marc Le Grand", "Marie-Laure De La Tour": a particle and the word it
        # opens go together, or stay when one word alone would be left.
        cut = len(words) - 1
        while cut > 1 and fold(words[cut - 1]) in _PARTICLES:
            cut -= 1
        if cut < 2:
            break
        words = words[:cut]
    if not 2 <= len(words) <= 6 or fold(words[-1]) in _PARTICLES:
        return None
    name = " ".join(words)
    if not NAME_RE.fullmatch(name):
        return None
    folded = [fold(w) for w in words]
    if folded[0] in _PLACE_STARTS and len(words) == 2:
        return None
    if folded[0] in ("la", "le", "les", "los", "las", "the", "der", "die"):
        return None
    # A word after a particle is a family name: Le Grand, De La Tour.
    parts = [p for i, w in enumerate(words) for p in folded[i].split("-")
             if w[0].isupper() and not (i > 1 and folded[i - 1] in _PARTICLES)]
    if any(p in _NOT_NAMES and p not in _PLACE_STARTS and p not in ("la", "du", "de") for p in parts):
        return None
    if " ".join(folded) in _NOBODY:
        return None
    # "VOIR LA SUITE", "NOS TARIFS": a phrase all in capitals of two letters.
    if all(len(p) < 3 for p in parts):
        return None
    return name

'use strict';
/* ===== GUIDE =====
   The page #/guide: a question answered step by step in the sample report,
   then how a report is read. Each step is a link that opens the sample as the
   step describes it, so it can be followed or left at any point.

   What the steps say of the sample is held to its data by
   backend/tests/test_demo_report.py: a sentence changed here is changed there.
   The text lives in this file and not in the dictionary of app.js, being read
   whole and in one place only.

   Loaded before app.js, whose helpers are called once the page is shown. */
const Guide = (() => {
  const at = (state) => '#/s/' + Demo.ID + '?' + new URLSearchParams(state).toString();

  // The searches of the steps, the same in both languages.
  const STEPS = [
    { q: 'cat:connection_strings' },
    { q: 'id:=10.12.4.17' },
    { q: 'acme_app' },
    { q: 'page:/debug.php' },
  ];

  const TEXT = {
    en: {
      title: 'Guide',
      intro: 'WayTrace lists what the archived pages of a site showed, with the dates. This page follows one investigation in the sample report, then says how to read a report of your own.',
      open: 'Open the sample report',
      case_h: 'An investigation, step by step',
      question: 'The question: in 2012, a forgotten test page of acme-industries.example showed how to connect to its database. Was removing that page enough? The company and all its data are invented; the method is the one for a real site.',
      steps: [
        ['Start from the leaks. List the connection strings.',
          'One of the four is `mysql://acme_app:****@10.12.4.17:3306/acme_prod`. It names an account, a server and a production database. It was seen once, on 22 September 2012, on /debug.php. Its state is Page gone: on 16 March 2013 the address no longer answered. So far, a mistake that was put right.'],
        ['Follow the address of the server. Open the finding and choose 10.12.4.17 under Same identifier, or search for it.',
          'Five findings carry it. One is an HTML comment, `Debug: db host is 10.12.4.17, replica 10.12.4.18`, seen on 93 captures of ordinary pages from March 2010 to December 2016. The address was public before the test page, and stayed so for years after it was removed.'],
        ['Follow the account. Search for acme_app.',
          'An error message on /phpinfo.php says `Access denied for user \'acme_app\'@\'10.12.4.21\'`. It dates from May 2009. The name of the account was known three years before the password, with the address of a second server.'],
        ['Go back to the page and list everything it showed.',
          '27 findings share /debug.php: an AWS key, the storage where the nightly backups went, the password of the staging site. The database was not the only thing to change.'],
      ],
      answer_h: 'The answer',
      answer: 'No. The page was removed within six months, but the account had been public since May 2009 and the address of the server since March 2010, and that address was still in the pages in December 2016. Whoever handles this today checks that the password, the AWS key and the staging password were changed, and that the backups are no longer readable.',
      not_h: 'What the report does not say',
      not: ['Whether anybody used any of it. An archive shows what was published, not who read it.',
        'Whether the password was changed. WayTrace masks it, and never tries it.',
        'Exactly when the comment disappeared. It was last seen in December 2016, and its state is Not read again: more recent captures exist that this scan did not read.'],
      states_h: 'The states',
      states: 'A state says what became of a value, and rests on a capture you can open from the detail of the finding. “Removed” is only written when the page was read again without the value. When nothing settles it, the report says so.',
      search_h: 'Searching',
      search: 'The field over the findings takes words and fields, separated by spaces: every one has to match. A minus sign leaves out. The Syntax button lists the fields and gives searches made from the report on screen. For a word that no category lists, use the Page text tab.',
      searches: [['level:leak state:removed', 'leaks that were taken off their page'], ['cat:email after:2020', 'e-mail addresses still seen in 2020 or later'],
        ['host:staging -cat:assets', 'what the staging site showed, without its files'], ['with:p.lefebvre', 'what was on the same captures as this address']],
      cards_h: 'Cards and watched terms',
      cards: 'The Cards tab puts together what the pages give of one person, one organisation or one machine, and says why each line is there. Names that only look alike are listed apart, for you to decide. Watched terms are a list of your own, names, e-mails, numbers or domains, kept in your browser: each report marks the findings that hold one, and can look for them in the text of its pages.',
      cards_go: [['#/s/demo?view=cards', 'Cards of the sample'], ['#/terms', 'Watched terms']],
      file_h: 'The case file',
      file: 'In the detail of a finding, To check, Kept and Set aside sort what you read, and a note says why. These marks then appear in the left column (under Filters on a phone), where they filter the list. The case file is kept in your browser, one per domain. It is not sent to the server, and a shared link does not carry it: use Export, which can add it to the file.',
      keys_h: 'Keyboard',
      keys: 'In a report:',
    },
    fr: {
      title: 'Guide',
      intro: "WayTrace liste ce que les pages archivées d'un site ont montré, avec les dates. Cette page suit une enquête dans le rapport d'exemple, puis explique comment lire votre propre rapport.",
      open: "Ouvrir le rapport d'exemple",
      case_h: 'Une enquête, pas à pas',
      question: "La question : en 2012, une page de test oubliée d'acme-industries.example montrait comment se connecter à sa base de données. Retirer cette page a-t-il suffi ? L'entreprise et toutes ses données sont inventées ; la méthode est celle d'un vrai site.",
      steps: [
        ['Partir des fuites. Lister les chaînes de connexion.',
          "L'une des quatre est `mysql://acme_app:****@10.12.4.17:3306/acme_prod`. Elle nomme un compte, un serveur et une base de production. Elle a été vue une seule fois, le 22 septembre 2012, sur /debug.php. Son état est Page disparue : le 16 mars 2013, l'adresse ne répondait plus. Jusqu'ici, une erreur corrigée."],
        ["Suivre l'adresse du serveur. Ouvrir la trouvaille et choisir 10.12.4.17 sous Même identifiant, ou la chercher.",
          "Cinq trouvailles la portent. L'une est un commentaire HTML, `Debug: db host is 10.12.4.17, replica 10.12.4.18`, vu sur 93 captures de pages ordinaires de mars 2010 à décembre 2016. L'adresse était publique avant la page de test, et l'est restée des années après son retrait."],
        ['Suivre le compte. Chercher acme_app.',
          "Un message d'erreur sur /phpinfo.php dit `Access denied for user 'acme_app'@'10.12.4.21'`. Il date de mai 2009. Le nom du compte était connu trois ans avant le mot de passe, avec l'adresse d'un second serveur."],
        ["Revenir à la page et lister tout ce qu'elle montrait.",
          "27 trouvailles ont en commun /debug.php : une clé AWS, le stockage où partaient les sauvegardes de nuit, le mot de passe du site de préproduction. La base n'était pas la seule chose à changer."],
      ],
      answer_h: 'La réponse',
      answer: "Non. La page a été retirée en moins de six mois, mais le compte était public depuis mai 2009 et l'adresse du serveur depuis mars 2010, et cette adresse était encore dans les pages en décembre 2016. Qui traite le sujet aujourd'hui vérifie que le mot de passe, la clé AWS et celui de la préproduction ont été changés, et que les sauvegardes ne sont plus lisibles.",
      not_h: 'Ce que le rapport ne dit pas',
      not: ["Si quelqu'un s'en est servi. Une archive montre ce qui a été publié, pas qui l'a lu.",
        "Si le mot de passe a été changé. WayTrace le masque, et ne l'essaie jamais.",
        "Quand exactement le commentaire a disparu. Il a été vu pour la dernière fois en décembre 2016, et son état est Non relue : des captures plus récentes existent, que ce scan n'a pas lues."],
      states_h: 'Les états',
      states: "Un état dit ce qu'une valeur est devenue, et s'appuie sur une capture que l'on ouvre depuis le détail de la trouvaille. « Retirée » n'est écrit que si la page a été relue sans la valeur. Quand rien ne permet de trancher, le rapport le dit.",
      search_h: 'Chercher',
      search: "Le champ au-dessus des trouvailles prend des mots et des champs, séparés par des espaces : tous doivent correspondre. Un signe moins exclut. Le bouton Syntaxe liste les champs et propose des recherches tirées du rapport affiché. Pour un mot qu'aucune catégorie ne liste, passer par l'onglet Texte des pages.",
      searches: [['niveau:fuite etat:retiree', 'fuites retirées de leur page'], ['cat:email apres:2020', 'adresses e-mail encore vues en 2020 ou après'],
        ['hote:staging -cat:assets', 'ce que montrait le site de préproduction, sans ses fichiers'], ['avec:p.lefebvre', 'ce qui se trouvait sur les mêmes captures que cette adresse']],
      cards_h: 'Les fiches et les termes suivis',
      cards: "L'onglet Fiches réunit ce que les pages donnent d'une personne, d'une organisation ou d'une machine, et dit pourquoi chaque ligne y est. Les noms qui se ressemblent seulement sont listés à part : à vous de trancher. Les termes suivis sont une liste à vous, noms, e-mails, numéros ou domaines, gardée dans votre navigateur : chaque rapport marque les trouvailles qui en contiennent un, et peut les chercher dans le texte de ses pages.",
      cards_go: [['#/s/demo?view=cards', "Fiches de l'exemple"], ['#/terms', 'Termes suivis']],
      file_h: 'Le dossier',
      file: "Dans le détail d'une trouvaille, À vérifier, Retenue et Écartée trient ce que vous lisez, et une note dit pourquoi. Ces marques apparaissent ensuite dans la colonne de gauche (sous Filtres sur un téléphone), où elles filtrent la liste. Le dossier est gardé dans votre navigateur, un par domaine. Il n'est pas envoyé au serveur, et un lien partagé ne l'emporte pas : passez par Exporter, qui peut le joindre au fichier.",
      keys_h: 'Clavier',
      keys: 'Dans un rapport :',
    },
  };

  const KEYS = [['/', 'kb.slash'], ['j k', 'kb.j'], ['v r x', 'kb.review'], ['c', 'kb.c'], ['t', 'kb.t'], ['e', 'kb.e'], ['?', 'kb.help']];

  // Between backquotes, a value as an archived page wrote it.
  const values = (text) => text.split('`').map((x, i) => (i % 2 ? `<code>${esc(x)}</code>` : esc(x))).join('');

  function html() {
    const g = TEXT[LANG === 'fr' ? 'fr' : 'en'];
    const h = (id, text) => `<h2 id="g-${id}">${esc(text)}</h2>`, p = (text) => `<p>${values(text)}</p>`;
    const go = (q) => `<a href="${escAttr(at({ q }))}"><code>${esc(q)}</code></a>`;
    return `<h1 class="page-title">${esc(g.title)}</h1>` + p(g.intro)
      + `<p><a href="#/s/${Demo.ID}">${esc(g.open)}</a></p>`
      + h('case', g.case_h) + p(g.question)
      + `<ol class="g-steps">` + g.steps.map(([todo, seen], i) => `<li><p>${esc(todo)} ${go(STEPS[i].q)}</p>${p(seen)}</li>`).join('') + `</ol>`
      + `<h3>${esc(g.answer_h)}</h3>` + p(g.answer)
      + `<h3>${esc(g.not_h)}</h3><ul>` + g.not.map(x => `<li>${esc(x)}</li>`).join('') + `</ul>`
      + h('states', g.states_h) + p(g.states)
      + `<dl class="g-states">` + Object.values(R2_STATE).map(s => `<dt><span class="glyph glyph-${s.cls}" aria-hidden="true"></span>${esc(t(s.label))}</dt><dd>${esc(t(s.tip))}</dd>`).join('') + `</dl>`
      + h('search', g.search_h) + p(g.search)
      + `<table class="g-table"><tbody>` + g.searches.map(([q, say]) => `<tr><td>${go(q)}</td><td>${esc(say)}</td></tr>`).join('') + `</tbody></table>`
      + h('cards', g.cards_h) + p(g.cards) + `<ul>` + g.cards_go.map(([to, say]) => `<li><a href="${escAttr(to)}">${esc(say)}</a></li>`).join('') + `</ul>`
      + h('file', g.file_h) + p(g.file)
      + `<div class="g-keys">` + h('keys', g.keys_h) + p(g.keys)
      + `<table class="g-table"><tbody>` + KEYS.map(([k, key]) => `<tr><td>${k.split(' ').map(x => `<kbd>${esc(x)}</kbd>`).join(' ')}</td><td>${esc(t(key))}</td></tr>`).join('') + `</tbody></table></div>`;
  }

  function render() {
    const box = document.getElementById('guide-body');
    if (box) box.innerHTML = html();
    document.title = TEXT[LANG === 'fr' ? 'fr' : 'en'].title + ' · WayTrace';
  }

  return { render, html, STEPS, TEXT };
})();

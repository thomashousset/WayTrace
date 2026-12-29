"""One word for one thing, in the rail, the table, the cards and the
options of a scan: "Fichiers du site" named both a category (favicons, CSS)
and the option that reads the scripts and robots.txt; one number was
"Identifiants d'entreprise (FR)" in the rail and "Numéro d'entreprise" on
its card; the dates were "Première / Dernière vue" in the table and "Vue
dès / Vue jusqu'à" in the cards."""
from tests.node_page import needs_node, page

WORDS = """out.w = page.run(`(() => { const k = (...keys) => keys.map(x => t(x));
  return { asset: t(CAT_LABELS.assets), option: t('sf.title'), company: t(CAT_LABELS.french_business_ids), card: t('cd.k.company'),
    europe: t(CAT_LABELS.company_registrations), table: k('rp.col.first', 'rp.col.last'), cards: k('cd.c.first', 'cd.c.last'),
    sort: k('cd.sort.first', 'cd.sort.last') }; })()`);"""


@needs_node
def test_a_category_an_option_and_a_date_each_have_one_name():
    for lang in ("en", "fr"):
        w = page(WORDS, lang=lang)["w"]
        assert w["asset"] != w["option"], lang
        assert w["table"] == w["cards"] == w["sort"], (lang, w)
        # The number of a company is called so on its card, in the rail, in France and elsewhere.
        stem = w["card"].split()[0].rstrip("s").lower()
        assert w["company"].lower().startswith(stem) and w["europe"].lower().startswith(stem), (lang, w)
    fr = page(WORDS, lang="fr")["w"]
    assert fr["asset"] == "Fichiers statiques" and fr["table"] == ["Première vue", "Dernière vue"]
    assert fr["company"] == "Numéros d'entreprise (FR)"

"""The extraction categories, each declared once.

A category used to be written down in thirteen files: its extractor, a line
of the dispatch table of extract.py, one of finalize.ALL_CATEGORIES and a
block of finalize_accum, a branch of item_value, a block of highlights.py, an
entry of export_formats.CATEGORY_INFO, a row of docs/SCHEMA.md and five places
of frontend/app.js. Eight parity tests existed because those copies drifted.

Now one ``CategorySpec`` says it all, and the rest is derived from it:

* ``ALL_CATEGORIES``, the dispatch table of extract.py and the order it runs;
* the shape of a finding: ``fields`` are put first by finalize_accum, in that
  order, with their defaults; ``value`` is what item_value returns;
* the highlights of a category whose rules are declared here (``rules``);
* the catalogue of the command line (export_formats.CATEGORY_INFO);
* the category table of docs/SCHEMA.md and the category declarations of
  frontend/app.js (labels, descriptions, French texts, groups, levels),
  written by ``python -m services.extractor --write`` (run from
  backend/) and checked by tests/test_category_registry.py, which also fails
  on a category declared by half.

The 48 categories older than the registry are declared in
core_categories.py, their extractors and highlight rules left where they
were. A category added since is one module of this package, named
``<category>_extract.py``, that ends with ``CATEGORY = CategorySpec(...)``,
plus its line in ``CATEGORY_MODULES`` below.
"""
from __future__ import annotations

import importlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

LEVELS = ("LEAK", "PIVOT", "CONTEXT", "BACKGROUND")

# The groups of the category picker (setup wizard, per-scan options, settings
# page): key -> (dictionary key, English name). The French names are in the
# dictionary of app.js under the same keys.
GROUPS: dict[str, tuple[str, str]] = {
    "sensitive": ("setup.grp.sensitive", "Sensitive exposure"),
    "identity": ("setup.grp.identity", "Identity & pivots"),
    "tech": ("setup.grp.tech", "Tech & infrastructure"),
    "analytics": ("setup.grp.analytics", "Analytics & tracking"),
    "content": ("setup.grp.content", "Content & metadata"),
}

# The modules of the categories added after the registry, in the order of the
# report: each holds one category, as ``CATEGORY``. A module that declares a
# CATEGORY and is not listed here fails tests/test_category_registry.py.
CATEGORY_MODULES: tuple[str, ...] = (
    # Leaks and development leftovers.
    "source_code_leaks_extract", "url_credentials_extract", "assigned_secrets_extract", "error_messages_extract",
    "server_paths_extract", "sensitive_paths_extract", "internal_hosts_extract",
    # Technical surface, dated.
    "cms_components_extract", "js_libraries_extract", "external_resources_extract", "csp_sources_extract",
    "related_domains_extract",
    # Identifiers of accounts and tenants.
    "microsoft365_tenants_extract", "baas_configs_extract", "cloud_resource_ids_extract", "affiliate_ids_extract",
    "gravatar_hashes_extract", "usernames_extract", "bank_details_extract", "company_registrations_extract",
    # Channels and shares.
    "invite_links_extract", "messaging_handles_extract", "shared_documents_extract",
    "paste_and_file_hosting_extract", "darknet_addresses_extract",
)

# The setting that turns on the categories marked ``personal`` (config.py,
# PERSONAL_DATA_CATEGORIES): its description in the settings page.
PERSONAL_SETTING = "personal_data_categories"
PERSONAL_SETTING_TEXT = {
    "en": "Run the categories that collect personal data (local account names, messaging handles, "
          "bank details). Off by default: a scan then leaves them empty.",
    "fr": "Exécuter les catégories qui collectent des données personnelles (identifiants de comptes "
          "locaux, identifiants de messagerie, coordonnées bancaires). Désactivé par défaut : un scan "
          "les laisse alors vides.",
}


class _Key:
    """Stands for the accumulator key of a finding in ``fields``."""

    def __repr__(self) -> str:
        return "KEY"


KEY = _Key()

# ``rules=LEGACY``: the highlight rules of the category are those of
# highlights.compute_highlights, written before the registry existed.
LEGACY = "legacy"

_TEMPLATE_FIELD_RE = re.compile(r"\{([a-z_]+)\}")


@dataclass(frozen=True)
class Rule:
    """One highlight of a category: the findings it covers (``where``), the
    level it gives them, an English title (``{count}`` is their number), a
    few values as detail, and its key: stable from one version to the next,
    ``<level>.<category>[.<what>]``, what an interface translates the
    highlight by (its one param is ``count``). It says what was found, not
    what to do with it."""

    level: str
    title: str
    where: Callable[[dict], bool] | None = None
    detail: Callable[[list[dict]], str] | None = None
    key: str = ""


@dataclass(frozen=True)
class CategorySpec:
    """Everything the system knows about one category.

    name         the key, as stored in a report: the only place it is written.
    level        the highest level a highlight can give a finding of it
                 (BACKGROUND: never highlighted). With declared ``rules``, it
                 is the highest level of those rules.
    group        its group in the category picker (GROUPS).
    label        {"en", "fr"}: its name in the report and the exports.
    description  {"en", "fr"}: what it captures and what to do with it.
    fields       (name, default) pairs finalize_accum puts first on every
                 finding, in this order. ``KEY`` is the accumulator key; a type
                 (dict, list) gives a new empty one each time.
    value        the canonical value of a finding (CSV, JSON Lines, the
                 report row, the values of a highlight): a function of the
                 finding, or a tuple of terms the frontend reads the same
                 way, each a field name or a template such as
                 "{vendor}:{tenant_id}" that applies when all its fields are
                 set; the first term that gives something wins.
    extract      what fills it, page by page: a function of the
                 ExtractionContext, or "module:function" in this package.
                 None when another pass fills it (then ``filled_by`` says
                 which).
    rules        its highlight rules, or LEGACY (they are in highlights.py).
    triggers     lowercase literals: the extractor runs on a page only when
                 one of them is in it. Empty: it always runs (its patterns
                 are still gated one by one, see prefilter.py).
    personal     it collects personal data: off unless the instance turns
                 on PERSONAL_DATA_CATEGORIES.
    run_first    a leak: runs before the others, so a page that spends its
                 time budget has at least been read for it.
    value_doc    the Value column of docs/SCHEMA.md; derived from a tuple
                 ``value`` when empty.
    other_fields the "Other fields" column of docs/SCHEMA.md.
    post         run on the accumulator of the whole scan before it is
                 finalized (gravatar_hashes names the addresses behind the
                 hashes, once every address is known).
    """

    name: str
    level: str
    group: str
    label: Mapping[str, str]
    description: Mapping[str, str]
    fields: tuple[tuple[str, object], ...]
    value: Callable[[dict], object] | tuple[str, ...]
    extract: Callable | str | None
    filled_by: str = ""
    rules: tuple[Rule, ...] | str = ()
    triggers: tuple[str, ...] = ()
    personal: bool = False
    run_first: bool = False
    value_doc: str = ""
    other_fields: str = ""
    post: Callable[[dict], None] | None = None
    _resolved: list = field(default_factory=list, repr=False, compare=False)

    # --- the value of a finding ------------------------------------------

    def item_value(self, item: dict):
        if callable(self.value):
            return self.value(item)
        for term in self.value:
            if "{" in term:
                names = _TEMPLATE_FIELD_RE.findall(term)
                if all(item.get(n) for n in names):
                    return _TEMPLATE_FIELD_RE.sub(lambda m: str(item.get(m.group(1))), term)
                continue
            found = item.get(term)
            if found:
                return found
        return None

    # --- a finding as the report stores it --------------------------------

    def finalize(self, entries: dict) -> list[dict]:
        """The accumulator entries of the category as findings: the declared
        fields first, taken out of the entry (or their default), then the
        rest of the entry as it was. The entries are emptied of those fields,
        as finalize_accum always did."""
        out = []
        for key, entry in entries.items():
            head = {}
            for name, default in self.fields:
                if default is KEY:
                    default = key
                elif isinstance(default, type):
                    default = default()
                head[name] = entry.pop(name, default)
            head.update(entry)
            out.append(head)
        return out

    # --- what fills it ----------------------------------------------------

    def extractor(self) -> Callable | None:
        if not self._resolved:
            fn = self.extract
            if isinstance(fn, str):
                module, _, attr = fn.partition(":")
                fn = getattr(importlib.import_module(f"{__package__}.{module}"), attr)
            self._resolved.append(fn)
        return self._resolved[0]

    @property
    def legacy_rules(self) -> bool:
        return self.rules == LEGACY

    def documented_value(self) -> str:
        if self.value_doc:
            return self.value_doc
        terms = [f"`{t.replace('{', '').replace('}', '')}`" for t in self.value]
        return ", else ".join(terms)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

REGISTRY: dict[str, CategorySpec] = {}


def _register(spec: CategorySpec) -> None:
    if spec.name in REGISTRY:
        raise ValueError(f"category declared twice: {spec.name}")
    REGISTRY[spec.name] = spec


def _load() -> None:
    from . import core_categories
    for spec in core_categories.CORE:
        _register(spec)
    for module in CATEGORY_MODULES:
        _register(importlib.import_module(f"{__package__}.{module}").CATEGORY)


_load()


def names() -> list[str]:
    """Every category, in the order of the report: ALL_CATEGORIES."""
    return list(REGISTRY)


def result_order() -> list[str]:
    """The order of the categories in a finalized report. The 48 older
    categories keep the one stored reports have; the others follow."""
    from .core_categories import RESULT_ORDER
    return list(RESULT_ORDER) + [n for n in REGISTRY if n not in RESULT_ORDER]


def dispatch_order() -> list[str]:
    """The categories with an extractor, in the order they run on a page
    (before the leaks are moved first). The older ones keep the order their
    results depend on; the others follow in registry order."""
    from .core_categories import DISPATCH_ORDER
    return list(DISPATCH_ORDER) + [
        n for n, s in REGISTRY.items() if n not in DISPATCH_ORDER and s.extract is not None]


def extractors() -> dict[str, Callable]:
    """category -> its page extractor, in dispatch order."""
    return {name: REGISTRY[name].extractor() for name in dispatch_order()}


def leaks_first() -> tuple[str, ...]:
    from .core_categories import LEAKS_FIRST
    return tuple(LEAKS_FIRST) + tuple(
        n for n, s in REGISTRY.items() if s.run_first and n not in LEAKS_FIRST)


def personal() -> frozenset[str]:
    return frozenset(n for n, s in REGISTRY.items() if s.personal)


def switched_off() -> frozenset[str]:
    """The categories no page is read for on this instance: the personal-data
    ones, unless the setting turns them on. Read on every page, so a change
    from the settings page applies to the next one."""
    try:
        from config import settings
        enabled = bool(getattr(settings, PERSONAL_SETTING, False))
    except ImportError:  # pragma: no cover - the package used outside the app
        enabled = False
    return frozenset() if enabled else personal()


def catalog() -> dict[str, dict[str, str]]:
    """name -> label, level and description, in English: the catalogue of
    the command line and of docs/SCHEMA.md."""
    return {n: {"label": s.label["en"], "level": s.level, "description": s.description["en"]}
            for n, s in REGISTRY.items()}


# ---------------------------------------------------------------------------
# What is written from the registry: docs/SCHEMA.md and frontend/app.js
# ---------------------------------------------------------------------------

_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DOC = _ROOT / "docs" / "SCHEMA.md"
APP_JS = _ROOT / "frontend" / "app.js"

def schema_table() -> str:
    lines = [
        f"The {len(REGISTRY)} categories, in the order of `ALL_CATEGORIES`. \"Value\" is the field the",
        "canonical value is read from (`services/extractor/item_values.py`), which is",
        "the `value` of the CSV and of a JSON Lines line. \"Always present\" are the",
        "fields every finding of the category has, besides the common ones. \"Other",
        "fields\" are those some extractors add; they may change. \"Level\" is the",
        "highest level a finding of the category can be given (BACKGROUND: never",
        "highlighted), as `python -m waytrace categories` lists them.",
        "",
        "| Category | Value | Always present | Other fields | Level |",
        "|---|---|---|---|---|",
    ]
    for name, spec in REGISTRY.items():
        always = ", ".join(f"`{f}`" for f, _ in spec.fields)
        other = f" {spec.other_fields} " if spec.other_fields else " "
        lines.append(f"| `{name}` | {spec.documented_value()} | {always} |{other}| {spec.level} |")
    off = [n for n in REGISTRY if REGISTRY[n].personal]
    if off:
        lines += [
            "",
            "Off unless the instance sets `PERSONAL_DATA_CATEGORIES=1`, because they",
            "collect personal data: " + ", ".join(f"`{n}`" for n in off) + ". A scan run",
            "without the setting lists them with no finding.",
        ]
    return "\n".join(lines)


def highlight_keys_table() -> str:
    """The keys of every highlight rule, with the level and the English
    template of the title (``{name}`` stands for a param)."""
    from .highlights import HIGHLIGHT_KEYS
    lines = [
        "Every key a highlight can have, with the English template of its title: an",
        "interface writes the highlight in another language from its key and its",
        "`params`, each `{name}` of the template being the param of that name.",
        "",
        "| Key | Level | Title |",
        "|---|---|---|",
    ]
    rows = list(HIGHLIGHT_KEYS.items())
    for spec in REGISTRY.values():
        if not spec.legacy_rules:
            rows += [(rule.key, rule.title) for rule in spec.rules]
    for key, template in rows:
        lines.append(f"| `{key}` | {key.split('.', 1)[0].upper()} | {template.replace('|', '/')} |")
    return "\n".join(lines)


def _js(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def frontend_blocks() -> dict[str, str]:
    """name of a generated block of app.js -> its content."""
    # Keys older scans may carry for a category since renamed: the report
    # still names them.
    from .core_categories import LABEL_ALIASES
    labels = ["const CAT_LABELS = {"]
    labels += [f"  {n}: {_js(s.label['en'])}," for n, s in REGISTRY.items()]
    labels.append("  // Keys of scans saved before a category was renamed.")
    labels += [f"  {k}: {_js(v['en'])}," for k, v in LABEL_ALIASES.items()]
    labels.append("};")
    labels.append("// Highest level a finding of the category can be given, its picker group,")
    labels.append("// and whether it collects personal data (empty unless the instance turns")
    labels.append("// on PERSONAL_DATA_CATEGORIES).")
    labels.append("const CAT_META = {")
    labels += [f"  {n}: {{level: {_js(s.level)}, group: {_js(s.group)}, personal: {str(s.personal).lower()}}},"
               for n, s in REGISTRY.items()]
    labels.append("};")
    fr: dict[str, str] = {}
    for spec in REGISTRY.values():
        fr.setdefault(spec.label["en"], spec.label["fr"])
        fr.setdefault(spec.description["en"], spec.description["fr"])
    for alias in LABEL_ALIASES.values():
        fr.setdefault(alias["en"], alias["fr"])
    fr.setdefault(PERSONAL_SETTING_TEXT["en"], PERSONAL_SETTING_TEXT["fr"])
    labels.append("// French names and descriptions of the categories, added to the dictionary.")
    labels.append("const CAT_I18N_FR = {")
    labels += [f"  {_js(en)}: {_js(text)}," for en, text in fr.items()]
    labels.append("};")
    labels.append("Object.assign(I18N.fr, CAT_I18N_FR);")

    groups = ["const CAT_GROUPS = ["]
    for key, (i18n_key, english) in GROUPS.items():
        cats = ", ".join(_js(n) for n, s in REGISTRY.items() if s.group == key)
        groups.append(f"  {{key: {_js(i18n_key)}, en: {_js(english)}, cats: [{cats}]}},")
    groups.append("];")

    descriptions = ["const CAT_DESCRIPTIONS = {"]
    descriptions += [f"  {n}: {_js(s.description['en'])}," for n, s in REGISTRY.items()]
    descriptions.append("};")
    descriptions.append("// Where _v2ItemValue reads the value of a finding of the categories it has")
    descriptions.append("// no case for: the first term that gives something, a field or a template")
    descriptions.append("// whose fields are all set (item_value() on the server, the same terms).")
    descriptions.append("const CAT_VALUE_TERMS = {")
    descriptions += [f"  {n}: [{', '.join(_js(t) for t in s.value)}],"
                     for n, s in REGISTRY.items() if not callable(s.value)]
    descriptions.append("};")
    return {"category labels": "\n".join(labels), "category groups": "\n".join(groups),
            "category descriptions": "\n".join(descriptions)}


def rendered(path: Path, blocks: dict[str, str], html_comment: bool) -> str:
    """The text of ``path`` with each generated block replaced by ``blocks``:
    what lies between its BEGIN line and its END line."""
    text = path.read_text(encoding="utf-8")
    open_, close = ("<!-- ", " -->") if html_comment else ("// ", "")
    for name, body in blocks.items():
        begin = text.find(f"\n{open_}BEGIN GENERATED: {name} ")
        end = text.find(f"\n{open_}END GENERATED: {name}{close}\n", begin + 1)
        if begin == -1 or end == -1:
            raise ValueError(f"{path.name}: no generated block '{name}'")
        start = text.index("\n", begin + 1) + 1
        text = text[:start] + body + text[end:]
    return text


def outputs() -> dict[Path, str]:
    """Every file written from the registry, with the text it must have."""
    return {
        SCHEMA_DOC: rendered(SCHEMA_DOC, {"categories": schema_table(), "highlight keys": highlight_keys_table()},
                             html_comment=True),
        APP_JS: rendered(APP_JS, frontend_blocks(), html_comment=False),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog="python -m services.extractor",
        description="Write (or check) the files derived from the category registry: "
                    "the category table of docs/SCHEMA.md and the category declarations of frontend/app.js.")
    parser.add_argument("--write", action="store_true", help="rewrite the files that differ")
    args = parser.parse_args(argv)
    stale = [p for p, text in outputs().items() if p.read_text(encoding="utf-8") != text]
    if args.write:
        for path, text in outputs().items():
            if path in stale:
                path.write_text(text, encoding="utf-8")
                print(f"wrote {path.relative_to(_ROOT)}")
        return 0
    for path in stale:
        print(f"out of date: {path.relative_to(_ROOT)} (run with --write)")
    return 1 if stale else 0


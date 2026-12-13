"""What the dataset schema says about translation: which fields, from which language, into which, and how strongly.

Read from a ckanext-scheming schema dict, in one of two ways:

- **A settings field**: the one schema field that carries ``translation_targets`` (``translation_hashes`` in the
  example). It also stores the translation checksums (see rules.py) and holds ``source_language``,
  ``target_languages`` (language -> ``required``, ``recommended`` or ``optional``), ``translation_glossary``
  (language -> {source term: target term}) and ``translation_instructions`` (language -> guidance for the AI).
- **The multilingual fields themselves**, when no field carries ``translation_targets``: every ckanext-fluent field
  whose name ends in ``_translated`` and that lists ``form_languages``.

A catalogue may add an optional top-level block (both keys optional)::

    ai_translation:
      level: recommended     # optional (default), recommended or required, for the multilingual fields' languages
      source: Our guidelines # where the requirement comes from, shown with a finding

Which schema (:func:`active_profile`): the file named by ``ckanext.ai_translation.schema_file``, else the dataset schema
ckanext-scheming has loaded, else none (no translation). :func:`build_profile` itself needs no CKAN and no file.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import Mapping, Optional

from ckanext.ai_translation import language_codes
from ckanext.ai_translation.localization import pick_language, site_language

SUFFIX = "_translated"
BLOCK = "ai_translation"
SCHEMA_FILE_OPTION = "ckanext.ai_translation.schema_file"
LEVELS = ("required", "recommended", "optional")


def core_name(name: str) -> str:
    """The plain field a multilingual field stands for: ``title_translated`` -> ``title``."""
    return name[: -len(SUFFIX)] if name.endswith(SUFFIX) else name


@dataclass(frozen=True)
class TranslationProfile:
    """The translation settings of one dataset schema.

    ``translation_targets`` maps the source field to the multilingual field that holds its translations, e.g.
    ``{"title": "title_translated", "tag_string": "keywords_translated"}``; empty means nothing is translated.
    """

    name: str = "schema"
    translation_targets: Mapping[str, str] = field(default_factory=dict)
    source_language: str = "en"
    target_languages: Mapping[str, str] = field(default_factory=dict)
    translation_glossary: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    translation_instructions: Mapping[str, str] = field(default_factory=dict)
    # The hidden field that stores the checksums, or None when the settings come from the multilingual fields.
    translation_state_field: Optional[str] = None
    # Where the requirement comes from, shown with a finding; empty means the profile's name.
    translation_source: str = ""
    field_labels: Mapping[str, object] = field(default_factory=dict)
    # Per multilingual (target) field: its scheming preset (``fluent_markdown`` …) and whether the schema marks it
    # ``ai_translate: true``. Used for the further fields the AI may translate (extra_fields.py).
    field_presets: Mapping[str, str] = field(default_factory=dict)
    ai_translate_marks: frozenset = frozenset()
    # Every multilingual field of the schema (source field -> multilingual field), whether or not the translation
    # settings name it: the further fields the AI may translate are chosen among these (extra_fields.py).
    multilingual_fields: Mapping[str, str] = field(default_factory=dict)

    @property
    def enabled(self) -> bool:
        return bool(self.translation_targets and self.target_languages)

    def label(self, field_name: str, translate: bool = True) -> str:
        """The field's label in the page's language (a schema may give one per language), else its name. A plain label
        goes through the page's translations unless ``translate`` is false (the label sent to the AI is the schema's)."""
        label = self.field_labels.get(field_name, field_name)
        if isinstance(label, Mapping):
            label = pick_language(dict(label), default=field_name)
        elif translate and isinstance(label, str) and label:
            # As ckanext-scheming shows a plain label: through the page's translations ("Title" is "Titel" on a Swedish
            # page; a browser test 2026-11-24 found "Title, engelska").
            try:
                import ckan.plugins.toolkit as toolkit

                label = toolkit._(label)
            except Exception:
                pass
        return str(label)


def build_profile(schema: Mapping[str, object], *, name: str = "schema",
                  source_language: Optional[str] = None) -> TranslationProfile:
    """The translation settings of an already-parsed scheming schema. No file or CKAN access.

    ``source_language`` is the portal's main language: the source of translations derived from the multilingual fields
    (without it nothing is derived), and the default for a settings field without ``source_language``.
    """
    block = dict(schema.get(BLOCK) or {})
    fields = [f for f in schema.get("dataset_fields", []) if isinstance(f, Mapping) and "field_name" in f]
    present = {f["field_name"] for f in fields}
    keywords_field = "tag_string" if "tag_string" in present else None
    level = str(block.get("level") or "optional")
    if level not in LEVELS:
        level = "optional"

    # The portal's language as the multilingual fields write it: sv for ckan.locale_default sv_SE (language_codes.py).
    offered = schema_languages(schema)
    if source_language:
        source_language = language_codes.match(source_language, offered) or source_language
    settings = (_settings_field(fields, source_language, offered)
                or _fluent_fields(fields, keywords_field, source_language, level, schema.get("form_languages")))
    return TranslationProfile(name=name, translation_source=str(block.get("source") or ""),
                              field_labels=_labels(fields), field_presets=_presets(fields),
                              multilingual_fields=_multilingual(fields, keywords_field, schema.get("form_languages")),
                              ai_translate_marks=frozenset(f["field_name"] for f in fields if f.get("ai_translate") is True),
                              **settings)


def schema_languages(schema: Mapping[str, object]) -> list:
    """The language codes of a schema's multilingual boxes, as ckanext-fluent writes them: each field's
    ``form_languages`` and the schema's own; with neither, fluent uses the base languages of the portal's locales, so
    the portal's language as its base (``sv`` for ``sv_SE``)."""
    fields = [f for f in schema.get("dataset_fields", []) if isinstance(f, Mapping)]
    offered = [str(lang) for f in fields for lang in (f.get("form_languages") or [])]
    offered += [str(lang) for lang in (schema.get("form_languages") or [])]
    if not offered:
        offered = [language_codes.base(site_language())]
    return list(dict.fromkeys(offered))


def _presets(fields) -> dict:
    """Each field's preset, form snippet and validators in one text, which tells a Markdown box (``fluent_markdown``, or
    ``fluent_core_translated`` with ``form_snippet: fluent_markdown.html``) and a list (``fluent_tags``)."""
    return {f["field_name"]: " ".join(str(f.get(key) or "") for key in ("preset", "form_snippet", "validators"))
            for f in fields}


def _multilingual(fields, keywords_field, schema_languages=None) -> dict:
    """Source field -> multilingual field, for every ckanext-fluent field ending in ``_translated`` with
    ``form_languages`` of its own or the schema's (as fluent reads them). A tag field is the keywords'."""
    out = {}
    for f in fields:
        name = f["field_name"]
        if not name.endswith(SUFFIX) or not (f.get("form_languages") or schema_languages):
            continue
        is_tags = "fluent_tags" in " ".join(str(f.get(k) or "") for k in ("preset", "form_snippet", "validators"))
        source = keywords_field if is_tags else core_name(name)
        if source and source not in out:
            out[source] = name
    return out


def _labels(fields) -> dict:
    """Each field's label, and the plain field's too: ``title_translated`` carries the label of ``title``."""
    labels = {}
    for f in fields:
        label = f.get("label", f["field_name"])
        labels[f["field_name"]] = label
        core = core_name(f["field_name"])
        if core != f["field_name"] and "label" in f:
            labels[core] = label
        elif core not in labels:
            labels[core] = label
    return labels


def _settings_field(fields, source_language, offered=()) -> dict:
    """The settings from the one field that carries ``translation_targets`` (target field -> source field)."""
    for f in fields:
        targets = f.get("translation_targets")
        if not targets:
            continue
        languages = dict(f.get("target_languages") or {})
        own = str(f.get("source_language") or source_language or site_language())
        return {
            "translation_targets": {core_name(source): target for target, source in targets.items()},
            "source_language": language_codes.match(own, offered) or own,
            "target_languages": {str(lang): str(lvl or "recommended") for lang, lvl in languages.items()},
            "translation_glossary": {str(lang): dict(terms or {})
                                     for lang, terms in (f.get("translation_glossary") or {}).items()},
            "translation_instructions": {str(lang): str(text).strip()
                                         for lang, text in (f.get("translation_instructions") or {}).items()},
            "translation_state_field": f["field_name"],
        }
    return {}


def _fluent_fields(fields, keywords_field, source_language, level, schema_languages=None) -> dict:
    """The settings read from the multilingual (ckanext-fluent) fields themselves.

    A tag field (preset ``fluent_tags``) is translated from the keywords field, any other from the field of the same name
    without the suffix. The target languages are the ones the fields offer, apart from the source language, at ``level``
    (``optional`` by default: the AI may be asked, but no finding is raised).
    """
    if not source_language:
        return {}
    targets, languages = {}, []
    for f in fields:
        name = f["field_name"]
        offered = f.get("form_languages") or schema_languages   # the field's own, else the schema's (as fluent reads them)
        if not offered or not name.endswith(SUFFIX):
            continue
        source = keywords_field if f.get("preset") == "fluent_tags" else core_name(name)
        if not source:
            continue
        targets[source] = name
        languages.extend(str(lang) for lang in offered if not language_codes.same(lang, source_language))
    if not targets or not languages:
        return {}
    return {"translation_targets": targets, "source_language": source_language,
            "target_languages": {lang: level for lang in dict.fromkeys(languages)}}


# --- which schema applies (needs CKAN) -------------------------------------------------------------------------------

def _portal_language() -> Optional[str]:
    import ckan.plugins.toolkit as toolkit

    return toolkit.config.get("ckan.locale_default") or None


def _scheming_schema():
    """The dataset schema ckanext-scheming has loaded, or None without scheming."""
    try:
        from ckanext.scheming.helpers import scheming_get_dataset_schema
    except ImportError:
        return None
    try:
        return scheming_get_dataset_schema("dataset")
    except Exception:   # scheming loaded but no dataset schema configured
        return None


@functools.lru_cache(maxsize=8)
def _profile_from_file(path: str, source_language: Optional[str]) -> TranslationProfile:
    import yaml

    with open(path, "r", encoding="utf-8") as fh:
        schema = yaml.safe_load(fh) or {}
    return build_profile(schema, name="schema_file", source_language=source_language)


def profile_source() -> tuple:
    """Where the schema comes from: ``("schema_file", path)``, ``("scheming", "")`` or ``("none", "")``."""
    import ckan.plugins.toolkit as toolkit

    path = (toolkit.config.get(SCHEMA_FILE_OPTION) or "").strip()
    if path:
        return "schema_file", path
    if _scheming_schema():
        return "scheming", ""
    return "none", ""


def active_profile() -> TranslationProfile:
    """The translation settings of this portal (see the module docstring). Empty without a schema."""
    mode, detail = profile_source()
    if mode == "schema_file":
        return _profile_from_file(detail, _portal_language())
    if mode == "scheming":
        return build_profile(_scheming_schema(), name="scheming", source_language=_portal_language())
    return TranslationProfile(name="none")

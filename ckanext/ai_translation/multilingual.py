"""Multilingual title, description and keywords with ckanext-fluent, for any catalogue.

ckanext-fluent stores a text as ``title_translated = {"sv": ..., "en": ...}`` and fills CKAN's own
``title`` only when a dataset is *read*. The database column and everything that reads it (lists,
search, other extensions) would stay empty. Two validators in the schema complete fluent_text:

    validators: ai_translation_fluent_from_core fluent_text ai_translation_fluent_to_core

- **from_core** (before fluent_text): a call that has ``title`` but no ``title_translated`` (an older API
  call, an import) gets the text as the default language's version.
- **to_core** (after fluent_text): writes the default language's text to the plain field and, when the
  field has ``fluent_required_language``, requires it. fluent's own ``required: true`` cannot be used: it
  demands every form language, and the others should be optional.

Keywords: ``ai_translation_fluent_tags_strip`` trims what fluent_tags leaves untrimmed, and
``ai_translation_fluent_tags_output`` survives an empty stored value (fluent's own crashes
package_show). The default language is ``ckan.locale_default``, as the field's boxes write it (``sv`` for ``sv_SE``,
see ``main_language`` and language_codes.py).

``scheming_missing_required_fields`` is an empty stand-in for a helper that ckanext-fluent chains on and
that only exists in ckanext-scheming's unreleased master; CKAN refuses to start without it. It is
registered only when scheming has no such helper of its own.
"""

from __future__ import annotations

import json

import ckan.plugins.toolkit as toolkit

from ckanext.ai_translation import language_codes
from ckanext.ai_translation.localization import _

SUFFIX = "_translated"


def default_language() -> str:
    return toolkit.config.get("ckan.locale_default") or "en"


def form_languages(field=None, schema=None) -> list:
    """The languages of a multilingual field's boxes, as ckanext-fluent finds them: the field's ``form_languages``, else
    the schema's, else the base languages of the portal's locales (``sv`` for ``sv_SE``). Fluent writes them as BCP 47
    (``pt-BR``)."""
    try:
        from ckanext.fluent.helpers import fluent_form_languages

        return list(fluent_form_languages(field, schema=schema) or [])
    except Exception:
        pass
    if field and field.get("form_languages"):
        return list(field["form_languages"])
    if schema and schema.get("form_languages"):
        return list(schema["form_languages"])
    return [language_codes.base(default_language())]


def main_language(field=None, schema=None) -> str:
    """The portal's language as the multilingual field writes it: ``sv`` for ``ckan.locale_default = sv_SE`` when the
    field has the box ``sv`` (language_codes.py). Without a field, as the schema's ``title_translated`` writes it."""
    default = default_language()
    if field is None:
        try:
            from ckanext.ai_translation.schema import _scheming_schema

            schema = _scheming_schema() or {}
            field = next((f for f in schema.get("dataset_fields", []) if isinstance(f, dict)
                          and f.get("field_name") == "title_translated"), None)
        except Exception:
            schema = None
    return language_codes.match(default, form_languages(field, schema)) or default


def _core_key(key):
    name = key[-1]
    return key[:-1] + (name[: -len(SUFFIX)] if name.endswith(SUFFIX) else name,)


def _missing(value):
    return value is toolkit.missing or value is None or value == "" or value == {}


def _form_fields_present(key, data):
    prefix = key[-1] + "-"
    extras = data.get(key[:-1] + ("__extras",), {}) or {}
    return any(name.startswith(prefix) for name in extras)


def fluent_from_core(field, schema):
    def validator(key, data, errors, context):
        if not _missing(data.get(key, toolkit.missing)) or _form_fields_present(key, data):
            return
        core = data.get(_core_key(key), toolkit.missing)
        if not _missing(core):
            data[key] = json.dumps({main_language(field, schema): core}, ensure_ascii=False)
    return validator


def fluent_to_core(field, schema):
    required = field.get("fluent_required_language")

    def validator(key, data, errors, context):
        if errors.get(key):
            return
        value = data.get(key)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = {main_language(field, schema): value}
        value = value if isinstance(value, dict) else {}
        # The core field (title, notes) gets the main language's text; when that box is empty, the required language's,
        # rather than an empty title (review 2026-12-13).
        text = (language_codes.lookup(value, main_language(field, schema))
                or (language_codes.lookup(value, required) if required else "") or "")
        # The required language's box, which need not be the main language's (review 2026-12-13).
        if required and not language_codes.lookup(value, required):
            errors[key[:-1] + (key[-1] + "-" + required,)] = [_("Missing value")]
            errors[key].append(_("Text in the default language is missing."))
            return
        data[_core_key(key)] = text
    return validator


def strip_tags_by_language(tags):
    """{lang: [" a", "b "]} -> {lang: ["a", "b"]}, without empty ones."""
    return {lang: [t.strip() for t in words or [] if isinstance(t, str) and t.strip()]
            for lang, words in tags.items()}


def fluent_tags_strip(value):
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        return json.dumps(strip_tags_by_language(parsed), ensure_ascii=False)
    if isinstance(value, dict):
        return strip_tags_by_language(value)
    return value


def fluent_tags_output(value):
    if isinstance(value, dict):
        return strip_tags_by_language(value)
    if value in (None, ""):
        return {}
    try:
        return strip_tags_by_language(json.loads(value))
    except (ValueError, AttributeError):
        return {}


def scheming_missing_required_fields(pages, data=None, package_id=None):
    return [[] for _ in pages]


def missing_fields_helper():
    """The stand-in, unless ckanext-scheming has the helper itself."""
    try:
        from ckanext.scheming import helpers
    except ImportError:
        return {}
    if hasattr(helpers, "scheming_missing_required_fields"):
        return {}
    return {"scheming_missing_required_fields": scheming_missing_required_fields}


def migrate(dry_run=False, echo=lambda text: None):
    """Give existing datasets their default-language text in the multilingual fields.

    Datasets made before the schema had ``title_translated`` have only ``title`` and ``notes``; the
    edit form would show empty boxes. The text is copied to ``*_translated = {default: text}``; no
    other language is invented. Touches only those fields, in the database, and reindexes the
    datasets it changed. Returns the number of datasets changed.
    """
    import ckan.model as model
    from ckan.lib.search import rebuild

    language = main_language()
    touched = set()
    for pkg in model.Session.query(model.Package).filter(model.Package.state != "deleted"):
        extras = pkg.extras
        for core, translated in (("title", "title_translated"), ("notes", "notes_translated")):
            current = getattr(pkg, core)
            if current and not extras.get(translated):
                echo("  dataset %s: %s" % (pkg.name, translated))
                if not dry_run:
                    extras[translated] = json.dumps({language: current}, ensure_ascii=False)
                touched.add(pkg.id)
    if not dry_run:
        model.Session.commit()
        for package_id in touched:
            rebuild(package_id)
    return len(touched)

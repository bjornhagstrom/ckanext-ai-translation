"""Translations: are they missing, and are they in step with the source text?

Two rules, per target language (the languages and their levels come from the schema, see schema.py):

- ``translation_missing``: the source text exists but the translation is missing. An error for a required language,
  information for a recommended one, no rule for an optional one.
- ``translation_outdated`` (warning): the source text has changed since the translation was last updated.

The second needs a memory of which source text the translation was made against. It is stored as a checksum per field
and language (``title_translated:en``) in the schema's hidden settings field (``translation_hashes`` in the example),
which the validator :func:`translation_state_validator` (``ai_translation_state``) updates when a dataset is saved: if
the translation changed in this save, or the checksum is missing, the checksum is recomputed. Otherwise it is kept, so
that a changed source text shows up as a deviation. The rule only compares; it saves nothing. Without a settings field
there are no checksums, and only missing translations are found.

Values are read in every form they occur in: ckanext-fluent's multilingual dict or JSON string, the form's separate
boxes (``title_translated-en``), and CKAN's tags (``tag_string`` or ``tags``).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import List, Mapping, Optional

from ckanext.ai_translation import language_codes
from ckanext.ai_translation.localization import _, language_name, site_language
from ckanext.ai_translation.schema import TranslationProfile

MISSING = "translation_missing"
OUTDATED = "translation_outdated"


@dataclass(frozen=True)
class Finding:
    """One thing the rules noticed: the field, ``error``/``warning``/``info``, a stable code, the editor's message, and
    where the requirement comes from. The same shape as a finding of ckanext-ai-metadata's rule engine."""

    field: Optional[str]
    severity: str
    code: str
    message: str
    source: str


def _plain(value: object) -> str:
    """A text as it is compared: a web form sends its line breaks as CRLF, the API and an import usually as LF, and that
    difference is no change of the text."""
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def source_digest(value: object) -> str:
    """A stable checksum of a source text or a list of keywords."""
    if isinstance(value, (list, tuple)):
        text = ",".join(sorted(str(v).strip().lower() for v in value if str(v).strip()))
    else:
        text = _plain(value)
    return _digest(text)


def digest_before(value: object) -> str:
    """The checksum as it was made up to 0.2.1: of the text with the line breaks it is stored with."""
    return source_digest(value) if isinstance(value, (list, tuple)) else _digest(str(value or "").strip())


def digest_crlf(value: object) -> str:
    """The checksum up to 0.2.1 of a text saved in the web form, also when the text has been stored with LF since."""
    return source_digest(value) if isinstance(value, (list, tuple)) else _digest(_plain(value).replace("\n", "\r\n"))


def is_current(digest: str, source: object) -> bool:
    """Whether a stored checksum is of this source text. One stored up to 0.2.1 is of the text as it was stored, or with
    CRLF, as the form sent it; it still counts, so that an upgrade marks no translation as outdated."""
    return digest in (source_digest(source), digest_before(source), digest_crlf(source))


def _as_dict(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _keywords(value: object) -> list:
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            name = item.get("name") if isinstance(item, dict) else item
            if name and str(name).strip():
                out.append(str(name).strip())
        return out
    return [v.strip() for v in str(value or "").split(",") if v.strip()]


def keywords_of(value: object) -> list:
    """Keywords as a list of words, from a list (of words or tag dicts) or a comma-separated text."""
    return _keywords(value)


def language_value(dataset: Mapping[str, object], field: str, language: str) -> object:
    """The ``language`` value of a multilingual field, whatever form it has."""
    # The form's box for the language, as the box writes its code (fluent writes pt-BR, CKAN pt_BR; language_codes.py).
    prefix = field + "-"
    boxes = {key[len(prefix):]: value for key, value in dataset.items()
             if isinstance(key, str) and key.startswith(prefix) and value not in (None, "")}
    code = language_codes.match(language, boxes.keys())
    if code is not None:
        return boxes[code]
    return language_codes.lookup(_as_dict(dataset.get(field)), language) or ""


def source_value(dataset: Mapping[str, object], source_field: str, source_language: str = "") -> object:
    """The source text: a plain field (title, description) or the keywords.

    The source language's box of the multilingual field comes first. When the dataset has that multilingual field, the
    plain field holds the portal's language (ckanext-fluent fills it from the portal's box), so it is only the source
    when the source language is the portal's: a schema whose source is English on a Swedish portal must not send the
    Swedish title as English text. Without the multilingual field, the plain field is the only text and the source.
    """
    if source_field == "tag_string":
        return _keywords(dataset.get("tag_string") or dataset.get("tags"))
    multilingual = f"{source_field}_translated"
    if source_language:
        value = language_value(dataset, multilingual, source_language)
        if value:
            return value
        has_boxes = multilingual in dataset or any(
            isinstance(key, str) and key.startswith(multilingual + "-") for key in dataset)
        if has_boxes and not language_codes.same(source_language, site_language()):
            return ""
    return dataset.get(source_field) or ""


def is_empty(value: object) -> bool:
    if isinstance(value, (list, tuple)):
        return not value
    if isinstance(value, dict):
        return not any(value.values())
    return not str(value or "").strip()


def stored_digests(dataset: Mapping[str, object], state_field: str) -> dict:
    return _as_dict(dataset.get(state_field)) if state_field else {}


def digest_key(target_field: str, language: str) -> str:
    return f"{target_field}:{language}"


def stored_digest(digests: Mapping[str, str], target_field: str, language: str, first_language: str):
    """A field's checksum for a language. A key without a language (stored data from before 2026-10-01, when English
    was the only target) is the first target language's: the datasets keep it, so it is still read."""
    key = digest_key(target_field, language)
    if key in digests:
        return digests[key]
    if language == first_language:
        return digests.get(target_field)
    return None


_SEVERITY = {"required": "error", "recommended": "info"}


def check_translations(dataset: Mapping[str, object], profile: TranslationProfile) -> List[Finding]:
    """The translation findings for one dataset (a ``package_show`` dict or the form's flat data)."""
    findings: List[Finding] = []
    if not profile.enabled:
        return findings
    digests = stored_digests(dataset, profile.translation_state_field or "")
    source_name = profile.translation_source or profile.name
    first = next(iter(profile.target_languages))
    for language, level in profile.target_languages.items():
        name = language_name(language)
        for source_field, target_field in profile.translation_targets.items():
            source = source_value(dataset, source_field, profile.source_language)
            if is_empty(source):
                continue
            target = language_value(dataset, target_field, language)
            label = profile.label(source_field)
            if is_empty(target):
                if level in _SEVERITY:
                    findings.append(Finding(
                        field=target_field, severity=_SEVERITY[level], code=MISSING,
                        message=(_("'{field}' has no version in {language}. It is required.")
                                 if level == "required" else
                                 _("'{field}' has no version in {language}. It is recommended.")
                                 ).format(field=label, language=name),
                        source=source_name))
                continue
            digest = stored_digest(digests, target_field, language, first)
            if digest is not None and not is_current(digest, source):
                findings.append(Finding(
                    field=target_field, severity="warning", code=OUTDATED,
                    message=_("'{field}' has changed since the version in {language} was "
                              "last updated. Check that the translation is still correct."
                              ).format(field=label, language=name),
                    source=source_name))
    return findings


def translation_state_validator(field, schema):
    """ckanext-scheming validator (``ai_translation_state``) for the hidden checksum field.

    The field's configuration in the schema (the same field the profile reads the language settings from, see
    schema.py)::

        translation_targets: {title_translated: title_translated,
                              notes_translated: notes_translated,
                              keywords_translated: tag_string}
        source_language: sv      # default: the portal's main language (ckan.locale_default), as the boxes write it
        target_languages: {en: recommended}

    The key is the translation field, the value the field the source text is read from. For a multilingual field it can
    be the field itself (the source language is read from the same dict).
    """
    targets = field.get("translation_targets") or {}
    # As the fluent fields write it: sv for ckan.locale_default sv_SE (language_codes.py).
    from ckanext.ai_translation.schema import schema_languages

    source_language = field.get("source_language") or language_codes.match(
        site_language(), schema_languages(schema or {})) or site_language()
    languages = list((field.get("target_languages") or {}).keys())

    def flat(data):
        """The flat CKAN data as a plain dict, including the form's extras."""
        out = {}
        for key, value in data.items():
            if len(key) == 1:
                out[key[0]] = value
        extras = data.get(("__extras",), {}) or {}
        if isinstance(extras, dict):
            out.update(extras)
        tags = [data[k] for k in sorted(data) if len(k) == 3 and k[0] == "tags" and k[2] == "name"]
        if tags and "tag_string" not in out:
            out["tags"] = tags
        return out

    def validator(key, data, errors, context):
        current = flat(data)
        package = context.get("package")
        old_extras = dict(getattr(package, "extras", {}) or {}) if package else {}
        old_digests = _as_dict(old_extras.get(key[-1]))
        digests = {}
        for target, source in targets.items():
            if source == target:
                src = language_value(current, target, source_language)
            else:
                src = source_value(current, source, source_language)   # as the check reads it (review 2026-12-13)
            for language in languages:
                new_value = language_value(current, target, language)
                if is_empty(new_value):
                    continue
                old_value = language_codes.lookup(_as_dict(old_extras.get(target)), language) or ""
                old = stored_digest(old_digests, target, language, languages[0])
                if old is None or not _same(new_value, old_value, source == "tag_string"):
                    digests[digest_key(target, language)] = source_digest(src)
                else:
                    digests[digest_key(target, language)] = old
        data[key] = json.dumps(digests, sort_keys=True) if digests else ""

    return validator


def _same(new_value: object, old_value: object, is_keywords: bool) -> bool:
    """Is the translation unchanged? Keywords are compared as sets, so that the form's "a, b" and a stored ["a", "b"]
    count as the same."""
    if is_keywords:
        return source_digest(_keywords(new_value)) == source_digest(_keywords(old_value))
    return _plain(new_value) == _plain(old_value)

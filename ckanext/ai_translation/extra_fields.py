"""Further fields the AI may translate, besides the title, description and keywords.

Every multilingual (ckanext-fluent) field in the schema is checked by the rules, but the AI translates only the title,
description and keywords, unless the portal turns a further field on: one at a time, like the further fields of
ckanext-ai-metadata. A field is on when

- the setting ``ckanext.ai_translation.translate_fields`` names it (space- or comma-separated source field names, or
  ``none`` for no further field; editable on ``/ckan-admin/ai-translation/fields``), or, when nothing is set,
- the schema marks its multilingual field ``ai_translate: true``.

Only text fields: a multilingual list (``fluent_tags``) is translated from the keywords and is no further field. At most
:data:`MAX_FIELDS` fields, and a text longer than :data:`MAX_LENGTH` characters is not sent (half a translation would be
wrong). No CKAN is needed apart from :func:`configured`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Optional

BUILT_IN = ("title", "notes", "tag_string")
SETTING = "ckanext.ai_translation.translate_fields"
NONE = "none"
MAX_FIELDS = 8
MAX_LENGTH = 5000
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


@dataclass(frozen=True)
class Candidate:
    """A further multilingual field: ``source`` (e.g. ``provenance``), ``target`` (``provenance_translated``)."""

    source: str
    target: str
    markdown: bool
    marked: bool
    usable: bool
    reason: str = ""   # why it cannot be used: "list", or "name" (a field name the AI request does not take)


def candidates(profile) -> list:
    """The schema's multilingual fields besides the title, description and keywords: the ones the translation settings
    name and every other ckanext-fluent field ending in ``_translated``, in that order."""
    out, seen = [], set()
    pairs = list(profile.translation_targets.items()) + list((profile.multilingual_fields or {}).items())
    for source, target in pairs:
        # Once per source and per multilingual field; the built-in three are no further fields.
        if source in BUILT_IN or source in seen or target in seen:
            continue
        seen.update((source, target))
        preset = (profile.field_presets or {}).get(target, "")
        reason = "list" if "fluent_tags" in preset else "" if _NAME.match(source) else "name"
        out.append(Candidate(source=source, target=target, markdown="markdown" in preset,
                             marked=target in profile.ai_translate_marks, usable=not reason, reason=reason))
    return out


def answer_limit(source: str) -> int:
    """The longest translation taken for a further field: room for a language that needs more words, but not an answer
    that is no translation of the source (at most twice the longest source text)."""
    return min(2 * MAX_LENGTH, max(3 * len(source), len(source) + 500))


def parse_names(value: object) -> list:
    """The names in a setting: separated by spaces or commas, in order, once each."""
    return list(dict.fromkeys(part for part in re.split(r"[\s,]+", str(value or "")) if part))


def valid_setting(value: object) -> str:
    """The setting as it is stored: names separated by a space, ``none``, or empty. Raises ValueError."""
    names = parse_names(value)
    if [n.lower() for n in names] == [NONE]:
        return NONE
    bad = [n for n in names if not _NAME.match(n)]
    if bad:
        raise ValueError(bad[0])
    return " ".join(names)


def configured() -> str:
    """The setting in force (saved on the settings page, else the server's configuration)."""
    import ckan.plugins.toolkit as toolkit

    return str(toolkit.config.get(SETTING) or "").strip()


def turned_on(profile, setting: Optional[str] = None) -> list:
    """The further fields the AI translates: the ones the setting names, else the ones the schema marks."""
    setting = configured() if setting is None else setting
    usable = [c for c in candidates(profile) if c.usable]
    names = parse_names(setting)
    if [n.lower() for n in names] == [NONE]:
        return []
    if names:
        by_name = {c.source: c for c in usable}
        picked = [by_name[n] for n in names if n in by_name]
    else:
        picked = [c for c in usable if c.marked]
    return picked[:MAX_FIELDS]


def over_limit(profile, setting: Optional[str] = None) -> list:
    """Fields that are named or marked but left out because only :data:`MAX_FIELDS` are translated."""
    setting = configured() if setting is None else setting
    names = parse_names(setting)
    if [n.lower() for n in names] == [NONE]:
        return []
    usable = [c for c in candidates(profile) if c.usable]
    if names:
        by_name = {c.source: c for c in usable}
        wanted = [by_name[n].source for n in names if n in by_name]
    else:
        wanted = [c.source for c in usable if c.marked]
    return wanted[MAX_FIELDS:]


def too_long(dataset, profile, candidate) -> bool:
    """Whether a field's source text is over the limit, and so is not sent."""
    from ckanext.ai_translation import rules

    value = rules.source_value(dataset, candidate.source, profile.source_language)
    return not isinstance(value, (list, dict)) and len(str(value or "").strip()) > MAX_LENGTH


def unknown(profile, setting: Optional[str] = None) -> list:
    """Names in the setting that are no usable further field (for the setup check)."""
    setting = configured() if setting is None else setting
    names = [n for n in parse_names(setting) if n.lower() != NONE]
    usable = {c.source for c in candidates(profile) if c.usable}
    return [n for n in names if n not in usable]


def ai_targets(profile, setting: Optional[str] = None, dataset=None) -> Mapping[str, str]:
    """Source field -> multilingual field, for everything the AI translates: the built-in three the schema has, and the
    further fields that are on. With ``dataset``: without a further field whose text is too long to be sent."""
    targets = {s: t for s, t in profile.translation_targets.items() if s in BUILT_IN}
    targets.update({c.source: c.target for c in turned_on(profile, setting)
                    if dataset is None or not too_long(dataset, profile, c)})
    return targets

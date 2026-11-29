"""The contract other extensions use. Import from here only; everything else in this package may change.

Version 0.x may still change this module; from 1.0 nothing here is removed or changed within a major version, and
``API_VERSION`` grows by one when something is added. A consumer checks the version it needs::

    try:
        from ckanext.ai_translation import api as translation
    except ImportError:
        translation = None

    def translation_findings(dataset):
        if translation is None or translation.API_VERSION < 1:
            return []
        return translation.findings(dataset)

The functions read the portal's dataset schema (see ``schema.py``); none of them raises, saves anything or calls an AI
service. Translating is done by this extension's own part of the dataset form and its actions, which check access.
"""

from __future__ import annotations

API_VERSION = 1

__all__ = ["API_VERSION", "languages", "source_language", "findings", "is_ready"]


def _profile():
    """The portal's translation settings, or None when there are none (or the schema cannot be read)."""
    from ckanext.ai_translation.schema import active_profile

    try:
        profile = active_profile()
    except Exception:
        return None
    return profile if profile.enabled else None


def languages() -> list:
    """The languages metadata is translated into, ``[{"code": "en", "label": "English"}]`` in the schema's order, with
    names in the page's language. Empty when the schema translates nothing."""
    from ckanext.ai_translation.localization import language_name

    profile = _profile()
    if profile is None:
        return []
    return [{"code": code, "label": language_name(code)} for code in profile.target_languages]


def source_language() -> str:
    """The language the metadata is written in (a code such as ``"sv"``): the schema's source language, else the portal's
    main language (``ckan.locale_default``)."""
    from ckanext.ai_translation.localization import site_language

    profile = _profile()
    return profile.source_language if profile is not None else site_language()


def findings(dataset) -> list:
    """The translation findings for one dataset (a ``package_show`` dict or a form's flat data), as plain dicts:
    ``{"field", "label", "severity", "code", "message", "source"}``. ``field`` is the multilingual field
    (``title_translated``), ``label`` its name in the page's language, ``severity`` ``error``/``warning``/``info``,
    ``code`` ``translation_missing`` or ``translation_outdated``. Empty when the schema translates nothing."""
    from ckanext.ai_translation.rules import check_translations

    profile = _profile()
    if profile is None or not isinstance(dataset, dict):
        return []
    try:
        found = check_translations(dataset, profile)
    except Exception:
        return []
    return [{"field": finding.field, "label": profile.label(finding.field or ""), "severity": finding.severity,
             "code": finding.code, "message": finding.message, "source": finding.source} for finding in found]


def is_ready() -> bool:
    """Can a translation be asked for here: the schema names languages to translate into and the AI connection can be
    used for translation."""
    from ckanext.ai_translation import ai

    if _profile() is None:
        return False
    try:
        return ai.ready()
    except Exception:
        return False

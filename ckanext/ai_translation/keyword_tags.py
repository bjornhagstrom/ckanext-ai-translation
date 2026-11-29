"""The dataset's keywords in the page's language (a browser test 2026-11-26: the English page showed the Swedish tags).

CKAN draws a dataset's tag row from its plain tags, which hold the source language, and its search and tag facet work on
them too. The translated keywords live in a multilingual field (e.g. ``keywords_translated``) that CKAN neither shows as
tags nor searches. So each target language's keywords are indexed in a field of their own, ``vocab_<field>_<language>``
(CKAN's Solr schema keeps ``vocab_*`` as multi-valued strings, as for vocabulary tags), and on a page in a target
language the tag row and its links use that field, and a facet for it stands next to CKAN's tag facet. On the source language's page, and for a dataset with
no keywords in the page's language, CKAN's own tags are shown as before.
"""

from __future__ import annotations

import json
import logging
import re
from collections import OrderedDict
from typing import Optional

import ckan.plugins.toolkit as toolkit

from ckanext.ai_translation import language_codes, rules
from ckanext.ai_translation.localization import ui_language

KEYWORDS = "tag_string"

log = logging.getLogger(__name__)


def _profile():
    """The active profile when it translates the keywords, else None."""
    from ckanext.ai_translation.schema import active_profile

    try:
        profile = active_profile()
    except Exception:
        return None
    if not profile.enabled or not profile.translation_targets.get(KEYWORDS):
        return None
    return profile


def index_field(target_field: str, language: str) -> str:
    """The search index field for one language's keywords, e.g. ``vocab_keywords_translated_en``."""
    return "vocab_%s_%s" % (target_field, re.sub(r"[^A-Za-z0-9]", "_", language))


def _keywords(data, target_field: str, language: str) -> list:
    value = rules.language_value(data, target_field, language)
    if rules.is_empty(value):
        # A portal without ckanext-scheming keeps the field as an extra (a JSON text).
        for extra in data.get("extras") or []:
            if isinstance(extra, dict) and extra.get("key") == target_field:
                value = rules.language_value({target_field: extra.get("value")}, target_field, language)
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    words = []
    for word in rules.keywords_of(value):
        if word not in words:
            words.append(word)
    return words


def add_to_index(pkg_dict: dict) -> dict:
    """IPackageController.before_dataset_index: each target language's keywords in their own field."""
    profile = _profile()
    if profile is None:
        return pkg_dict
    target = profile.translation_targets[KEYWORDS]
    data = pkg_dict
    try:
        data = json.loads(pkg_dict.get("validated_data_dict") or "") or pkg_dict
    except (TypeError, ValueError):
        pass
    for language in profile.target_languages:
        words = _keywords(data, target, language)
        if words:
            pkg_dict[index_field(target, language)] = words
    return pkg_dict


def page_language(profile) -> Optional[str]:
    """The target language the page is shown in, or None: the source language's page, or a language not translated
    into."""
    page = ui_language()
    if language_codes.same(page, profile.source_language):
        return None
    return next((code for code in profile.target_languages if language_codes.same(code, page)), None)


def page_keywords(pkg: dict) -> Optional[list]:
    """The tag row on a page in a target language, as ``[{"name", "url"}]``; None for CKAN's own row."""
    profile = _profile()
    language = page_language(profile) if profile else None
    if not language:
        return None
    target = profile.translation_targets[KEYWORDS]
    words = _keywords(pkg or {}, target, language)
    if not words:
        return None
    field = index_field(target, language)
    search = "%s.search" % ((pkg or {}).get("type") or "dataset")
    return [{"name": word, "url": toolkit.url_for(search, **{field: word})} for word in words]


def field_keywords(field_name: str, value) -> Optional[list]:
    """The multilingual keyword field's row on the dataset page (ckanext-fluent's display snippet ``fluent_tags.html``),
    as ``[{"name", "url"}]`` linked to a search in that language's index field; None for any other field, or a language
    that is not translated into, so that fluent's own list (linked to CKAN's tags) is shown. The language is the one
    ckanext-scheming shows: the page's, else the portal's, else the first (browser test 2026-11-27: the English words
    linked to a search on CKAN's tags, which found nothing)."""
    profile = _profile()
    if profile is None or field_name != profile.translation_targets[KEYWORDS] or not isinstance(value, dict) or not value:
        return None
    shown = next((key for key in (ui_language(), toolkit.config.get("ckan.locale_default") or "en") if key in value),
                 sorted(value)[0])
    code = next((code for code in profile.target_languages if language_codes.same(code, shown)), None)
    if code is None:
        return None
    words = []
    for word in rules.keywords_of(value[shown]):
        if word not in words:
            words.append(word)
    field = index_field(field_name, code)
    return [{"name": word, "url": toolkit.url_for("dataset.search", **{field: word})} for word in words] or None


def popular_keywords(limit: int = 12) -> Optional[list]:
    """The most used keywords in the page's language among the public datasets, as ``[{"name", "display_name", "count",
    "url"}]`` (the shape of ``h.get_facet_items_dict``), for a theme's start page; None on the source language's page or
    when no dataset has keywords in the page's language, so that the theme shows CKAN's tags. CKAN's start page asks
    only for the facets in ``search.facets``, not for those of IFacets, so the theme asks here."""
    profile = _profile()
    language = page_language(profile) if profile else None
    if not language:
        return None
    field = index_field(profile.translation_targets[KEYWORDS], language)
    context = {"user": getattr(toolkit.current_user, "name", None), "auth_user_obj": toolkit.current_user}
    try:
        result = toolkit.get_action("package_search")(context, {
            "q": "*:*", "rows": 0, "fq": 'capacity:"public"', "facet.field": [field], "facet.limit": int(limit)})
    except Exception:   # the start page must not fail on the search
        log.warning("The popular keywords in %s could not be searched", language, exc_info=True)
        return None
    items = ((result.get("search_facets") or {}).get(field) or {}).get("items") or []
    items = sorted(items, key=lambda item: (-int(item.get("count") or 0), str(item.get("display_name") or "")))
    return [{"name": item["name"], "display_name": item.get("display_name") or item["name"],
             "count": item.get("count"), "url": toolkit.url_for("dataset.search", **{field: item["name"]})}
            for item in items[:int(limit)] if item.get("name")] or None


def facets(facets_dict):
    """IFacets: next to CKAN's tag facet, the keywords of the page's language when it is a target language, and of any
    target language a search filters on (a filter needs its facet for its title: CKAN writes ``titles.get(field)``). Under
    the schema's label of the multilingual field, e.g. "Tags (English)". CKAN's tag facet stays: a dataset with no
    keywords in the page's language can still be found by its tags."""
    profile = _profile()
    if profile is None or "tags" not in facets_dict:
        return facets_dict
    target = profile.translation_targets[KEYWORDS]
    wanted = [page_language(profile)] + [code for code in profile.target_languages if index_field(target, code) in _filters()]
    added = OrderedDict()
    for code in wanted:
        if code and index_field(target, code) not in added:
            added[index_field(target, code)] = _facet_title(profile, target, code)
    if not added:
        return facets_dict
    result = OrderedDict()
    for key, title in facets_dict.items():
        result[key] = title
        if key == "tags":
            result.update(added)
    return result


def _filters():
    try:
        return set(toolkit.request.args.keys())
    except Exception:   # outside a request
        return set()


def _facet_title(profile, target, language):
    """The multilingual field's label (e.g. "Tags (English)"); a label without the language gets it added."""
    from ckanext.ai_translation.localization import language_name

    label = profile.label(target)
    name = language_name(language)
    return label if name.lower() in label.lower() else "%s (%s)" % (label, name)

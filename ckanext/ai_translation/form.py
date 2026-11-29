"""This extension's own part of the dataset form: the translation findings for the form as it is, the button that asks the
AI for translations, and an open proposal for the dataset. The template is ``ai_translation/snippets/form_section.html``,
the script ``assets/js/translation-form.js``.

Everything here is read-only: a suggestion goes into the form's input for its language, and nothing is saved until the
editor saves the dataset (all metadata text is read and approved by a person).
"""

from __future__ import annotations

import json
import logging

import ckan.plugins.toolkit as toolkit

from ckanext.ai_translation import api, rules
from ckanext.ai_translation.localization import language_name

log = logging.getLogger(__name__)


def _user():
    try:
        user = toolkit.current_user
        return user.name if user.is_authenticated else ""
    except Exception:
        return ""


def may_edit(package_id="", user=None):
    """Whether the user may edit the dataset (create one, for a new dataset). The AI call costs money: only editors."""
    user = _user() if user is None else user
    if not user:
        return False
    context = {"user": user}
    try:
        if package_id:
            toolkit.check_access("package_update", context, {"id": package_id})
        else:
            toolkit.check_access("package_create", context, {})
    except (toolkit.NotAuthorized, toolkit.ObjectNotFound):
        return False
    return True


def with_saved_state(draft, saved, profile):
    """A form draft carries no checksums (their field is hidden): take the saved dataset's, and count a translation that
    was changed in the form as made from the current source text, as saving the form will (see
    ``rules.translation_state_validator``). Without a checksum field, or a saved dataset, the draft as it is."""
    state = profile.translation_state_field
    if not state or not saved or draft.get(state):
        return draft
    digests = dict(rules.stored_digests(saved, state))
    first = next(iter(profile.target_languages), "")
    for source_field, target in profile.translation_targets.items():
        source = rules.source_value(draft, source_field, profile.source_language)
        for language in profile.target_languages:
            new = rules.language_value(draft, target, language)
            if rules.is_empty(new):
                continue
            old = rules.language_value(saved, target, language)
            if not rules._same(new, old, source_field == "tag_string"):
                digests[rules.digest_key(target, language)] = rules.source_digest(source)
            elif rules.digest_key(target, language) not in digests:
                kept = rules.stored_digest(digests, target, language, first)
                if kept is not None:
                    digests[rules.digest_key(target, language)] = kept
    return dict(draft, **{state: json.dumps(digests, sort_keys=True)})


def draft_findings(draft, saved=None):
    """The translation findings for a form draft (see :func:`with_saved_state`), as :func:`api.findings` gives them."""
    from ckanext.ai_translation.schema import active_profile

    try:
        profile = active_profile()
    except Exception:
        return []
    if not profile.enabled:
        return []
    return api.findings(with_saved_state(draft, saved, profile))


def ai_translation_check(context, data_dict):
    """The translation findings for the form as it is now (``dataset``, the unsaved form draft) or for a saved dataset
    (``id``). No AI, nothing saved. Same access as editing the dataset. Returns ``{"findings": [...]}``."""
    from ckanext.ai_translation.actions import _authorized_dataset

    dataset = _authorized_dataset(context, data_dict)
    saved = None
    if data_dict.get("dataset") is not None and dataset.get("id"):
        try:
            saved = toolkit.get_action("package_show")(dict(context), {"id": dataset["id"]})
        except toolkit.ObjectNotFound:
            saved = None
    return {"findings": draft_findings(dataset, saved)}


ai_translation_check = toolkit.side_effect_free(ai_translation_check)


def _proposals_table_exists():
    from ckan import model as ckan_model
    from sqlalchemy import inspect

    from ckanext.ai_translation.model import TranslationProposal

    try:
        return inspect(ckan_model.meta.engine).has_table(TranslationProposal.__tablename__)
    except Exception:
        return False


def pending_proposal(package_id, user=None):
    """The open translation proposal for a dataset, for the form: ``{"id", "created", "suggestions"}`` with the language
    names in the page's language, or None. Only one made from the dataset's current source text: an older one would
    translate text that is no longer there. None as well when the proposals table is missing (``ckan db upgrade -p
    ai_translation`` not run yet)."""
    from ckan import model as ckan_model

    from ckanext.ai_translation import proposals
    from ckanext.ai_translation.model import PENDING
    from ckanext.ai_translation.schema import active_profile

    user = _user() if user is None else user
    if not package_id or not user:
        return None
    if not _proposals_table_exists():
        # Asked before querying: a failed query would need a rollback, which throws away the request's other work.
        log.warning("The translation proposals cannot be read; run: ckan db upgrade -p ai_translation")
        return None
    try:
        item = proposals.latest(package_id)
    except Exception:
        ckan_model.Session.rollback()
        log.warning("The translation proposals cannot be read; run: ckan db upgrade -p ai_translation")
        return None
    if item is None or item.status != PENDING:
        return None
    try:
        dataset = toolkit.get_action("package_show")({"user": user}, {"id": package_id})
    except (toolkit.ObjectNotFound, toolkit.NotAuthorized):
        return None
    profile = active_profile()
    if proposals.digest_of(dataset, profile) != item.source_digest or proposals._source_changed(
            dataset, proposals.suggestions_of(item), profile):
        return None   # made from a source text the dataset no longer has
    # Only what is still open: a suggestion used in this form and saved is done.
    # Keywords are kept by still_open (they are added, not replaced); in the form they are done once there are some.
    suggestions = [suggestion for suggestion in proposals.still_open(dataset, proposals.suggestions_of(item))
                   if not (isinstance(suggestion.get("suggested_value"), list)
                           and rules.is_empty(suggestion.get("current_value", ""))
                           and not rules.is_empty(rules.language_value(
                               dataset, suggestion["target_field"], suggestion["language"])))]
    if not suggestions:
        return None
    for suggestion in suggestions:
        for code, label in (("language", "language_label"), ("source_language", "source_language_label")):
            if suggestion.get(code):
                suggestion[label] = language_name(suggestion[code])
        if suggestion.get("field") in profile.field_labels:
            suggestion["label"] = profile.label(suggestion["field"])
    return {"id": item.id, "created": item.created.strftime("%Y-%m-%d") if item.created else "",
            "suggestions": suggestions}


_FORM_KEY = "_translated-"


def _as_draft(data, saved):
    """After a validation error CKAN draws the form from the saved dataset updated with what was posted: the saved plain
    texts and checksums are mixed with the posted fluent inputs. Read such data as the script's draft is read: from the
    posted inputs, with the saved checksums (see :func:`with_saved_state`)."""
    from ckanext.ai_translation.schema import active_profile

    if not saved or not any(_FORM_KEY in str(key) for key in data):
        return data
    try:
        profile = active_profile()
    except Exception:
        return data
    draft = {key: value for key, value in data.items() if key != profile.translation_state_field}
    for source_field in profile.translation_targets:
        if "%s_translated-%s" % (source_field, profile.source_language) in draft:
            draft.pop(source_field, None)
    return draft


def form_section(data):
    """What the form's translation part needs, or None when it is not shown: the schema translates nothing, or the user
    may not edit the dataset. ``data`` is the form's data (a saved dataset's, or what was posted)."""
    data = data or {}
    languages = api.languages()
    if not languages:
        return None
    package_id = data.get("id") or ""
    user = _user()
    if not may_edit(package_id, user):
        return None
    saved = None
    if package_id:
        try:
            saved = toolkit.get_action("package_show")({"user": user}, {"id": package_id})
        except (toolkit.ObjectNotFound, toolkit.NotAuthorized):
            saved = None
    draft = _as_draft(dict(data), saved)
    return {
        "languages": languages,
        "source_language": api.source_language(),
        "source_language_label": language_name(api.source_language()),
        "findings": draft_findings(draft, saved),
        "proposal": pending_proposal(package_id, user) if package_id else None,
        "source_fields": _source_fields(),
        "labels": _page_labels(),
    }


def _page_labels():
    """The names of the fields and languages in the page's language, for the suggestions the script shows. The AI's
    answer comes from a worker or an API request, which names them in the portal's main language (a browser test
    2026-11-26 found "Title (English)" and "Swedish (källa)" on a Swedish page)."""
    from ckanext.ai_translation import extra_fields
    from ckanext.ai_translation.schema import active_profile

    try:
        profile = active_profile()
    except Exception:
        return {}
    codes = [profile.source_language, *profile.target_languages]
    return {"languages": {code: language_name(code) for code in codes},
            "fields": {source: profile.label(source) for source in extra_fields.ai_targets(profile)}}


def _source_fields():
    """The source fields of every multilingual field: a change to any of them may change the findings."""
    from ckanext.ai_translation.schema import active_profile

    try:
        return sorted(active_profile().translation_targets)
    except Exception:
        return []


def may_review_proposals(user=None):
    """Whether the proposals page has anything for the user to act on in principle: the schema translates, and they are a
    sysadmin or an editor or admin of an organization. For the link on the dashboard."""
    from ckan.authz import is_sysadmin

    user = _user() if user is None else user
    if not user or not api.languages():
        return False
    if is_sysadmin(user):
        return True
    try:
        return bool(toolkit.get_action("organization_list_for_user")({"user": user}, {"permission": "update_dataset"}))
    except Exception:
        return False

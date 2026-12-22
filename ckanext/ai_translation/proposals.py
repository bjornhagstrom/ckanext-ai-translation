"""Translation proposals for the whole catalogue.

``ai_translation_translate_dataset`` suggests translations for one dataset an editor has open. This module does it in bulk
(``ckan ai-translation propose``): it finds the datasets whose translation is missing (or out of date), asks the AI for
suggestions, and *stores* them as proposals. A proposal changes nothing. An editor reads it next to the source text on
``/ai-translation/proposals`` and applies it, edited or not, or rejects it (all metadata text is read and approved by a
person; nothing is saved or published by itself).

An applied proposal goes through ``package_patch`` as the editor, so the editor's permissions and the usual validators
apply, and the checksums of the source text (``ai_translation_state``) are updated as for any save. It is refused (and
marked stale) if the source text has changed since the proposal was made.
"""

from __future__ import annotations

import hashlib
import json
import logging

from ckan import model as ckan_model
from ckan.plugins import toolkit

from ckanext.ai_translation.localization import _
from ckanext.ai_translation.model import APPLIED, PENDING, REJECTED, STALE, TranslationProposal, _now
from ckanext.ai_translation.rules import (
    MISSING, OUTDATED, check_translations, digest_before, digest_crlf, language_value, source_digest, source_value)
from ckanext.ai_translation.rules import _as_dict, is_empty as rules_is_empty
from ckanext.ai_translation.schema import active_profile

log = logging.getLogger(__name__)

WANTED = (MISSING,)
WANTED_WITH_OUTDATED = (MISSING, OUTDATED)
PAGE = 200


class ProposalError(Exception):
    """A proposal could not be applied; the message is shown to the editor."""


def source_texts(dataset, profile):
    """The source-language texts a translation is made from, keyed by source field."""
    return {field: source_value(dataset, field, profile.source_language) for field in profile.translation_targets}


def digest_of(dataset, profile, digest=source_digest):
    """One digest of all the source texts of a dataset."""
    texts = source_texts(dataset, profile)
    parts = json.dumps({field: digest(value) for field, value in sorted(texts.items())})
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()


def same_source(item, dataset, profile):
    """Whether a stored proposal was made from the source texts the dataset has now. A digest stored up to 0.2.1 is of the
    texts with the line breaks they had then, and still counts (else an upgrade would ask the AI again for what
    the editors have rejected, and say that a text has changed when it has not)."""
    return item.source_digest in [digest_of(dataset, profile, digest) for digest in (source_digest, digest_before, digest_crlf)]


def needs_translation(dataset, profile, include_outdated=False):
    """Whether the rules find a translation missing (or, if asked, out of date) in a field the AI translates: a further
    field that is not turned on (extra_fields.py) is the editors' to translate, and is no reason for an AI call."""
    from ckanext.ai_translation import extra_fields

    codes = WANTED_WITH_OUTDATED if include_outdated else WANTED
    targets = extra_fields.ai_targets(profile, dataset=dataset)   # not a text too long to send
    fields = set(targets.values())
    if any(finding.code in codes and finding.field in fields for finding in check_translations(dataset, profile)):
        return True
    # A further field outside the translation settings' fields is not in the rules: a missing translation of it counts
    # here, so that the catalogue asks for it too.
    for source, target in targets.items():
        if source in profile.translation_targets or rules_is_empty(source_value(dataset, source, profile.source_language)):
            continue
        # As the rules: only a language whose translation is required or recommended (an optional one raises nothing).
        wanted = [language for language, level in profile.target_languages.items() if level in ("required", "recommended")]
        if any(rules_is_empty(language_value(dataset, target, language)) for language in wanted):
            return True
    return False


def latest(package_id):
    return (ckan_model.Session.query(TranslationProposal).filter_by(package_id=package_id)
            .order_by(TranslationProposal.created.desc()).first())


def candidates(context, profile, organization="", include_outdated=False, include_private=True):
    """Datasets with a translation to propose: no open proposal for the same source text, and nothing the editors have
    already decided on for it."""
    fq = ""
    if organization:
        org = toolkit.get_action("organization_show")(dict(context), {"id": organization})
        fq = "+owner_org:%s" % org["id"]
    start = 0
    while True:
        page = toolkit.get_action("package_search")(dict(context), {
            "fq": fq, "rows": PAGE, "start": start, "include_private": include_private, "sort": "name asc"})
        for dataset in page["results"]:
            if not needs_translation(dataset, profile, include_outdated):
                continue
            previous = latest(dataset["id"])
            # An applied proposal is not final: a language it lacked (one that failed) is still missing, and is asked for.
            if previous and previous.status in (PENDING, REJECTED) and same_source(previous, dataset, profile):
                continue
            yield dataset
        # The search may give fewer rows than asked for (``ckan.search.rows_max``): step by what it gave (review 2026-12-13).
        start += len(page["results"])
        if not page["results"] or start >= page["count"]:
            return


def _translate(context, dataset_id, missing_only=True):
    """The AI call, within the limits shared with the editors' translations (concurrency, pace, the breaker), waiting
    between tries as a worker would. The command is not a web request and is not counted against one person's quota.
    ``missing_only``: ask only for the translations that are missing (else, with ``--include-outdated``, all). A
    separate function so tests can replace it."""
    from ckanext.ai_translation import actions, jobs

    spec = actions.prepare_translation(dict(context), {"id": dataset_id, "missing_only": missing_only})
    return jobs.run_spec(spec)


def propose(context, dataset, profile=None, include_outdated=False, failed=None, public_only=False):
    """Ask the AI for suggestions for ``dataset`` and store them. Returns the new proposal, or ``None`` if there was
    nothing to suggest. Raises ``ValidationError`` or ``AIError`` when the AI call fails; the languages that failed while
    others succeeded are added to the list ``failed``, if given.

    A translation that exists is replaced only with ``include_outdated`` (the editor then sees the proposal and decides):
    otherwise a proposal only fills what is missing, so no one's translation is overwritten unseen."""
    profile = profile or active_profile()
    if public_only and toolkit.get_action("package_show")(dict(context), {"id": dataset["id"]}).get("private"):
        # Read from the database just before the call, not from the search index the list came from: a dataset made
        # private since is not sent to the AI service (review 2026-12-13).
        raise toolkit.ValidationError({"private": [_("The dataset is private; it is left out (--public-only).")]})
    result = _translate(context, dataset["id"], missing_only=not include_outdated)
    if failed is not None:
        failed.extend(item.get("language", "") for item in (result.get("failed") or []))
    # A suggestion identical to its source (text that is already in the target language) is no proposal.
    suggestions = [s for s in (result.get("suggestions") or [])
                   if not _same(s.get("source_value"), s.get("suggested_value"))
                   and (include_outdated or _missing(dataset, s))]
    if not suggestions:
        return None
    for suggestion in suggestions:   # what was there when proposed: a translation changed since is not overwritten
        suggestion["current_value"] = language_value(dataset, suggestion["target_field"], suggestion["language"]) or ""
    for old in ckan_model.Session.query(TranslationProposal).filter_by(package_id=dataset["id"], status=PENDING):
        old.status = STALE
    item = TranslationProposal(package_id=dataset["id"], status=PENDING, source_digest=digest_of(dataset, profile),
                               suggestions=json.dumps(suggestions, ensure_ascii=False))
    ckan_model.Session.add(item)
    ckan_model.Session.commit()
    return item


def _missing(dataset, suggestion):
    """Whether the dataset has no translation yet where the suggestion would go."""
    return not _as_list(language_value(dataset, suggestion["target_field"], suggestion["language"]))


def _same(source, suggestion):
    """Whether a suggested text says nothing new: equal to the source, ignoring case and spacing."""
    def norm(value):
        parts = value if isinstance(value, (list, tuple)) else [value]
        return sorted(" ".join(str(part or "").lower().split()) for part in parts)
    return norm(source) == norm(suggestion)


def suggestions_of(item):
    return json.loads(item.suggestions or "[]")


def still_open(dataset, suggestions):
    """The suggestions whose translation nobody has changed since the proposal was made (for example by using the
    suggestion in the dataset form and saving): applying one of the others would overwrite an editor's text. Keywords are
    added, never replaced, so they stay. A suggestion stored without ``current_value`` is kept."""
    def unchanged(suggestion):
        if "current_value" not in suggestion or isinstance(suggestion.get("suggested_value"), (list, tuple)):
            return True
        now = language_value(dataset, suggestion["target_field"], suggestion["language"]) or ""
        return _norm_text(now) == _norm_text(suggestion["current_value"])
    return [suggestion for suggestion in suggestions if unchanged(suggestion)]


def _source_changed(dataset, suggestions, profile):
    """Whether a suggestion's source text is no longer the dataset's. The digest covers the fields the translation
    settings name; a further field the AI translates may be outside them, so each suggestion is checked as well."""
    def norm(value):   # as the digest: spacing aside, case counts
        parts = value if isinstance(value, (list, tuple)) else [value]
        return sorted(" ".join(str(part or "").split()) for part in parts if str(part or "").strip())
    covered = set(profile.translation_targets)   # the digest already covers these
    return any(norm(source_value(dataset, s["field"], profile.source_language)) != norm(s.get("source_value"))
               for s in suggestions if "source_value" in s and s.get("field") and s["field"] not in covered)


def _norm_text(value):
    return " ".join(str(value or "").split()) if not isinstance(value, (list, tuple)) else value


def edit_key(suggestion):
    """The name of the form field an editor changes a suggestion in."""
    return "%s__%s" % (suggestion["target_field"], suggestion["language"])


def _unique(values):
    seen, out = set(), []
    for value in values:
        key = str(value).strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(str(value).strip())
    return out


def _as_list(value):
    if isinstance(value, (list, tuple)):
        return [str(part).strip() for part in value if str(part).strip()]
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def build_patch(dataset, suggestions, edits=None):
    """The ``package_patch`` data for applying ``suggestions`` (a list as stored), with the editor's text in ``edits``
    (keyed by :func:`edit_key`) in place of a suggestion's own."""
    edits = edits or {}
    patch = {}
    for suggestion in suggestions:
        target, language = suggestion["target_field"], suggestion["language"]
        text = edits.get(edit_key(suggestion))
        value = suggestion["suggested_value"] if text is None else text
        # A field stored as JSON text keeps its other languages too (review 2026-12-13).
        current = dict(patch.get(target) or _as_dict(dataset.get(target)))
        if isinstance(suggestion["suggested_value"], (list, tuple)):
            existing = _as_list(language_value(dataset, target, language))
            current[language] = _unique(existing + _as_list(value))
        else:
            current[language] = str(value).strip()
        patch[target] = current
    return patch


def _editable(user, package_id):
    """The dataset as ``user`` sees it, once they may edit it. Raises ``ProposalError`` otherwise."""
    context = {"user": user}
    try:
        toolkit.check_access("package_update", dict(context), {"id": package_id})
        return toolkit.get_action("package_show")(dict(context), {"id": package_id})
    except (toolkit.NotAuthorized, toolkit.ObjectNotFound):
        raise ProposalError(_("You may not edit this dataset."))


def apply(user, proposal_id, edits=None):
    """Apply a proposal as ``user``. Raises ``ProposalError`` with a message for the editor.

    ``edits`` is the form the editor sent: one field per suggestion the page showed (keyed by :func:`edit_key`). Only
    those suggestions are applied. A suggestion the page did not show, because a translation was there when it was
    shown and has been emptied since, is left out: nobody has read it (review 2026-12-13). ``None`` applies every open
    suggestion."""
    item = ckan_model.Session.get(TranslationProposal, proposal_id)
    if item is None or item.status != PENDING:
        raise ProposalError(_("This proposal is no longer open."))
    if not user:
        raise ProposalError(_("You may not edit this dataset."))
    dataset = _editable(user, item.package_id)
    profile = active_profile()
    if not same_source(item, dataset, profile) or _source_changed(dataset, suggestions_of(item), profile):
        item.status = STALE
        ckan_model.Session.commit()
        raise ProposalError(_("The text of the dataset has changed since this was proposed. Ask for a new proposal."))
    suggestions = still_open(dataset, suggestions_of(item))
    if edits is not None:
        suggestions = [suggestion for suggestion in suggestions if edit_key(suggestion) in edits]
    if not suggestions:
        item.status = STALE
        ckan_model.Session.commit()
        raise ProposalError(_("The translations of this proposal have been changed since it was made. Ask for a new proposal."))
    patch = build_patch(dataset, suggestions, edits)
    try:
        toolkit.get_action("package_patch")({"user": user}, dict(patch, id=item.package_id))
    except toolkit.ValidationError as error:
        ckan_model.Session.rollback()
        raise ProposalError(_("The dataset could not be saved: {message}").format(
            message="; ".join("%s: %s" % (key, ", ".join(map(str, value)))
                              for key, value in error.error_dict.items())))
    except toolkit.NotAuthorized:
        ckan_model.Session.rollback()
        raise ProposalError(_("You may not edit this dataset."))
    item = ckan_model.Session.get(TranslationProposal, proposal_id)
    item.status, item.decided, item.decided_by = APPLIED, _now(), user
    ckan_model.Session.commit()
    return item


def reject(user, proposal_id):
    item = ckan_model.Session.get(TranslationProposal, proposal_id)
    if item is None or item.status != PENDING:
        raise ProposalError(_("This proposal is no longer open."))
    if not user:
        raise ProposalError(_("You may not edit this dataset."))
    try:
        toolkit.check_access("package_update", {"user": user}, {"id": item.package_id})
    except (toolkit.NotAuthorized, toolkit.ObjectNotFound):
        raise ProposalError(_("You may not edit this dataset."))
    item.status, item.decided, item.decided_by = REJECTED, _now(), user
    ckan_model.Session.commit()
    return item


def pending_for(user, page=1, per_page=20, shift=0):
    """The open proposals ``user`` may act on, newest first: ``(rows, total)``. A sysadmin sees all; others the datasets of
    the organizations where they are editor or admin. ``shift``: that many proposals before this page were decided since
    the page before was shown, so the page starts that many earlier."""
    if not user:
        return [], 0
    query = ckan_model.Session.query(TranslationProposal).filter_by(status=PENDING)
    # Only datasets that are there: not deleted ones (review 2026-12-13), which a sysadmin or an editor could still open.
    ids = ckan_model.Session.query(ckan_model.Package.id).filter(ckan_model.Package.state == "active")
    if not _is_sysadmin(user):
        org_ids = [org["id"] for org in toolkit.get_action("organization_list_for_user")(
            {"user": user}, {"permission": "update_dataset"})]
        if not org_ids:
            return [], 0
        ids = ids.filter(ckan_model.Package.owner_org.in_(org_ids))
    query = query.filter(TranslationProposal.package_id.in_(ids.scalar_subquery()))
    total = query.count()
    rows = (query.order_by(TranslationProposal.created.desc())
            .offset(max(0, (page - 1) * per_page - shift)).limit(per_page).all())
    return rows, total


def _is_sysadmin(user):
    from ckan.authz import is_sysadmin
    return bool(user) and is_sysadmin(user)

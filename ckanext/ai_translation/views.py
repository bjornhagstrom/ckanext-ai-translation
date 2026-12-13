"""The translation settings page, for sysadmins: the instruction to the AI, and a trial on a dataset."""

from __future__ import annotations

import ckan.plugins.toolkit as toolkit
from flask import Blueprint, jsonify

from ckanext.ai_translation.localization import _, language_name

blueprint = Blueprint("ai_translation", __name__)


@blueprint.before_request
def _form_token_checked():
    """A form sent to this extension's pages carries CKAN's CSRF token, and it is checked here, the same on every CKAN
    version. As in CKAN, a request signed in with an API token is not checked (no cookie is involved), nor a site that
    has turned the check off (``WTF_CSRF_ENABLED``)."""
    from flask import current_app, g, request

    if request.method in ("GET", "HEAD", "OPTIONS") or g.get("login_via_auth_header"):
        return None
    csrf = current_app.extensions.get("csrf")
    if csrf is None or not current_app.config.get("WTF_CSRF_ENABLED", True):
        return None
    csrf.protect()   # a missing or wrong token: CKAN's 400 page
    return None


def _admin_context():
    user = toolkit.current_user
    return {"user": user.name if user.is_authenticated else ""}


def _dataset_id(text):
    """A dataset's name or id from what was typed: a name, or its address."""
    text = (text or "").strip().rstrip("/")
    if "/dataset/" in text:
        text = text.split("/dataset/", 1)[1].split("/", 1)[0].split("?", 1)[0]
    return text


def _source_language_name():
    """The source language's name, for the line at the top of the settings page; empty without a profile."""
    from ckanext.ai_translation.schema import active_profile

    try:
        return language_name(active_profile().source_language) or ""
    except Exception:
        return ""


def _per_language():
    """What the schema sends with every translation, per target language: its guidance and the size of its glossary."""
    from ckanext.ai_translation.schema import active_profile

    try:
        profile = active_profile()
    except Exception:
        return []
    return [{"language": language_name(code),
             "instructions": (profile.translation_instructions or {}).get(code, ""),
             "terms": len((profile.translation_glossary or {}).get(code, {}))}
            for code in profile.target_languages]


@blueprint.route("/ckan-admin/ai-translation", methods=["GET", "POST"], strict_slashes=False)
def settings_page():
    """The whole instruction to the AI for a translation; ours is only the default. "Try the translation" runs it with
    the text in the form on a dataset, without saving the text or changing the dataset."""
    from ckanext.ai_translation import ai, settings

    context = _admin_context()
    try:
        toolkit.check_access("ai_translation_settings", context, {})
    except toolkit.NotAuthorized:
        return toolkit.abort(403, _("Not authorized."))

    text = settings.instructions()
    errors, trial, dataset_text = {}, None, ""
    if toolkit.request.method == "POST":
        step = toolkit.request.form.get("step")
        if step == "reset":
            settings.reset()
            toolkit.h.flash_success(_("The default instruction applies again."))
            return toolkit.redirect_to("ai_translation.settings_page")
        text = toolkit.request.form.get("instructions") or ""
        if step == "try":
            dataset_text = toolkit.request.form.get("dataset") or ""
            try:
                trial = toolkit.get_action("ai_translation_translate_dataset")(
                    context, {"id": _dataset_id(dataset_text), "catalogue_instructions": text})
            except toolkit.ObjectNotFound:
                errors = {"dataset": [_("Dataset not found.")]}
            except toolkit.ValidationError as error:
                # Under the dataset, under the text (too long), or with the trial (the AI or the schema said no).
                key = ("dataset" if "id" in error.error_dict
                       else "instructions" if "catalogue_instructions" in error.error_dict else "trial")
                errors = {key: [str(v[0]) if isinstance(v, list) else str(v) for v in error.error_dict.values()]}
        else:
            try:
                settings.save_instructions(context, text)
            except toolkit.ValidationError as error:
                errors = error.error_dict
            else:
                toolkit.h.flash_success(_("The instruction is saved and applies now."))
                return toolkit.redirect_to("ai_translation.settings_page")

    return toolkit.render("ai_translation/admin/settings.html", {
        "instructions": text, "errors": errors, "trial": trial, "dataset": dataset_text,
        "default": settings.default_instructions(), "saved": settings.stored() is not None,
        "per_language": _per_language(), "source_language_name": _source_language_name(),
        "ai_problem": ai.problem(), "ai_settings_url": ai.settings_url(),
        "max_length": settings.INSTRUCTIONS_MAX_LENGTH,
    })


@blueprint.route("/ckan-admin/ai-translation/fields", methods=["GET", "POST"], strict_slashes=False)
def fields_page():
    """Which further multilingual fields the AI translates, besides the title, description and keywords
    (extra_fields.py). The portal ticks them one at a time; nothing else is sent."""
    from ckanext.ai_translation import ai, extra_fields, settings
    from ckanext.ai_translation.schema import active_profile

    context = _admin_context()
    try:
        toolkit.check_access("ai_translation_settings", context, {})
    except toolkit.NotAuthorized:
        return toolkit.abort(403, _("Not authorized."))
    errors = {}
    if toolkit.request.method == "POST":
        if toolkit.request.form.get("step") == "reset":
            settings.reset(settings.FIELDS)
            toolkit.h.flash_success(_("The server's setting applies again."))
            return toolkit.redirect_to("ai_translation.fields_page")
        ticked = toolkit.request.form.getlist("translate_field")
        value = " ".join(ticked) if ticked else extra_fields.NONE
        try:
            profile = active_profile()
            server = settings.validate_fields(settings.server_default(settings.FIELDS))
            # The same fields as the server's setting, in any order, and nothing in it to correct: nothing to save.
            same = (sorted(c.source for c in extra_fields.turned_on(profile, extra_fields.valid_setting(value)))
                    == sorted(c.source for c in extra_fields.turned_on(profile, server))
                    and not extra_fields.unknown(profile, server) and not extra_fields.over_limit(profile, server))
        except Exception:   # a value that is refused when it is saved, or a schema that cannot be read
            same = False
        try:
            if len(ticked) > extra_fields.MAX_FIELDS:
                raise toolkit.ValidationError({"translate_fields": [
                    _("Tick at most {count} fields.").format(count=extra_fields.MAX_FIELDS)]})
            settings.save_fields(context, value, same_as_server=same)
        except toolkit.ValidationError as error:
            errors = error.error_dict
        else:
            toolkit.h.flash_success(_("Saved. It applies now."))
            return toolkit.redirect_to("ai_translation.fields_page")

    try:
        profile = active_profile()
    except Exception:
        profile = None
    rows, on = [], set()
    if profile is not None:
        on = {c.source for c in extra_fields.turned_on(profile)}
        rows = [{"source": c.source, "target": c.target, "label": profile.label(c.source), "markdown": c.markdown,
                 "marked": c.marked, "usable": c.usable, "on": c.source in on,
                 "reason": _("a list, translated from the keywords") if c.reason == "list" else ""}
                for c in extra_fields.candidates(profile)]
    return toolkit.render("ai_translation/admin/fields.html", {
        "rows": rows, "errors": errors, "saved": settings.stored(settings.FIELDS) is not None,
        "server_default": settings.server_default(settings.FIELDS), "max_fields": extra_fields.MAX_FIELDS,
        "max_length": extra_fields.MAX_LENGTH, "unknown": extra_fields.unknown(profile) if profile else [],
        "over_limit": extra_fields.over_limit(profile) if profile else [],
        "ai_settings_url": ai.settings_url(),
    })


# --- Translation proposals --------------------------------------------------------------------------------------------
# Proposals are made by `ckan ai-translation propose` (see proposals.py). Here an editor reads each one next to the source
# text and applies it (edited or not) or rejects it. Applying writes as the editor, with the editor's permissions.

PROPOSALS_PAGE_SIZE = 20


def _signed_in_user():
    user = toolkit.current_user
    if not user.is_authenticated:
        return None
    return user.name


@blueprint.route("/ai-translation/proposals", strict_slashes=False)
def proposals_page():
    """The open translation proposals the user may act on, newest first. Editors reach it from their dashboard."""
    return _proposals("ai_translation.proposals_page", "ai_translation/proposals.html")


@blueprint.route("/ckan-admin/ai-translation/proposals", strict_slashes=False)
def admin_proposals_page():
    """The same list under the extension's one tab in the sysadmin pages."""
    try:
        toolkit.check_access("ai_translation_settings", _admin_context(), {})
    except toolkit.NotAuthorized:
        return toolkit.abort(403, _("Not authorized."))
    return _proposals("ai_translation.admin_proposals_page", "ai_translation/admin/proposals.html")


def _number(text, default: int) -> int:
    """A whole number from the address, or the default (also for "²", which isdigit() accepts and int() does not)."""
    try:
        return max(default, int(text or default))
    except ValueError:
        return default


def _proposals(endpoint: str, template: str):
    from ckan.lib.helpers import Page

    from ckanext.ai_translation import proposals
    from ckanext.ai_translation.schema import active_profile

    profile = active_profile()
    user = _signed_in_user()
    if not user:
        return toolkit.abort(403, _("Not authorized."))
    page, shift = _number(toolkit.request.args.get("page"), 1), _number(toolkit.request.args.get("shift"), 0)
    # shift: proposals decided on the page before without reloading it (assets/js/proposals.js), so none is skipped.
    rows, total = proposals.pending_for(user, page, PROPOSALS_PAGE_SIZE, shift=shift)
    last = max(1, -(-total // PROPOSALS_PAGE_SIZE))
    if page > last:   # the last page's proposals were all decided: show the page before it
        return toolkit.redirect_to(endpoint, page=last)
    cards = []
    for item in rows:
        try:
            dataset = toolkit.get_action("package_show")({"user": user}, {"id": item.package_id})
        except (toolkit.ObjectNotFound, toolkit.NotAuthorized):
            continue
        stored = proposals.suggestions_of(item)
        # As Apply will see it (review 2026-12-13): a proposal made from a source text the dataset no longer has cannot be
        # applied, and a suggestion whose translation was changed since is not applied, so neither is offered.
        stale = ""
        if (proposals.digest_of(dataset, profile) != item.source_digest
                or proposals._source_changed(dataset, stored, profile)):
            stale = _("The text of the dataset has changed since this was proposed. Ask for a new proposal.")
        suggestions = [] if stale else proposals.still_open(dataset, stored)
        if not stale and not suggestions:
            stale = _("The translations of this proposal have been changed since it was made. Ask for a new proposal.")
        for suggestion in suggestions:
            suggestion["edit_key"] = proposals.edit_key(suggestion)
            # The names of the languages in the page's language: a proposal made by the command was stored with the
            # command's (English) names.
            for code, label in (("language", "language_label"), ("source_language", "source_language_label")):
                if suggestion.get(code):
                    suggestion[label] = language_name(suggestion[code])
            # The field's name too, when the schema still has the field (browser test 2026-11-26).
            if suggestion.get("field") in profile.field_labels:
                suggestion["label"] = profile.label(suggestion["field"])
        cards.append({"item": item, "dataset": dataset, "suggestions": suggestions, "stale": stale})
    pager = Page(collection=[], page=page, item_count=total, items_per_page=PROPOSALS_PAGE_SIZE,
                 url=lambda **kw: toolkit.url_for(endpoint, **kw))
    from ckanext.ai_translation import ai

    admin = endpoint == "ai_translation.admin_proposals_page"
    return toolkit.render(template, extra_vars={"cards": cards, "total": total, "pager": pager,
                                                "back": "admin" if admin else "",
                                                "ai_settings_url": ai.settings_url() if admin else ""})


@blueprint.route("/ai-translation/proposals/decide", methods=["POST"], strict_slashes=False)
def proposals_decide():
    """Apply or reject proposals. Applying is explicit, and always needs the proposal's "I have read this" box ticked:
    one proposal with its own button, or all the ticked ones. Edited text replaces the suggestion. Rejecting needs no box."""
    from ckanext.ai_translation import proposals

    user = _signed_in_user()
    if not user:
        return toolkit.abort(403, _("Not authorized."))
    form = toolkit.request.form
    ticked = set(form.getlist("ticked"))
    errors, notes = [], []
    if form.get("apply_one"):
        action, ids = "apply_one", [form["apply_one"]]
        if form["apply_one"] not in ticked:
            # The box beside the button says it: the editor confirms having read the proposal before it changes a dataset.
            ids = []
            errors.append(_("Tick “I have read this and it can be applied” first, then apply."))
    elif form.get("reject_one"):
        action, ids = "reject_one", [form["reject_one"]]
    elif form.get("apply_ticked"):
        action, ids = "apply_ticked", form.getlist("ticked")
        if not ids:
            errors.append(_("Choose at least one proposal."))
    else:
        action, ids = "", []
        errors.append(_("Choose at least one proposal."))
    applied = rejected = 0
    for proposal_id in ids:
        prefix = "edit__%s__" % proposal_id
        edits = {key[len(prefix):]: value for key, value in form.items() if key.startswith(prefix)}
        try:
            if action == "reject_one":
                proposals.reject(user, proposal_id)
                rejected += 1
            else:
                proposals.apply(user, proposal_id, edits)
                applied += 1
        except proposals.ProposalError as error:
            errors.append(str(error))
    if applied:
        notes.append(toolkit.ungettext("{count} translation applied.", "{count} translations applied.",
                                       applied).format(count=applied))
    if rejected:
        notes.append(toolkit.ungettext("{count} proposal rejected.", "{count} proposals rejected.",
                                       rejected).format(count=rejected))
    if _wants_json():
        # assets/js/proposals.js: one proposal decided where the editor is on the page, without reloading it.
        return jsonify({"done": bool(applied or rejected), "messages": notes, "errors": errors})
    for message in errors:
        toolkit.h.flash_error(message)
    for message in notes:
        toolkit.h.flash_success(message)
    page = form.get("page", "1")
    endpoint = "ai_translation.admin_proposals_page" if form.get("back") == "admin" else "ai_translation.proposals_page"
    return toolkit.redirect_to(endpoint, page=page if page.isdigit() else 1)


def _wants_json() -> bool:
    return toolkit.request.accept_mimetypes.best == "application/json"

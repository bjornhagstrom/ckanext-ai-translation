"""The translation action: suggestions only, nothing is saved.

``ai_translation_translate_dataset`` translates a dataset's title, description and keywords (and the further fields the
portal has turned on, extra_fields.py) from the source language
into the schema's target languages, one AI request per language, and returns ``{"suggestions": [...], "failed": [...]}``.
An editor reads each suggestion and applies it (or not); this extension never writes a translation by itself. Same access
as editing the dataset: the AI call costs money, so a reader may not start it. Access is checked before any AI call.

The work is split in two so that a background job (jobs.py) can do the slow half: :func:`prepare_translation` (access, the
requests) runs in the web request, :func:`execute_translation` (the AI calls) wherever there is time.
"""

from __future__ import annotations

import logging
import re

import ckan.plugins.toolkit as toolkit

from ckanext.ai_translation import ai, rules
from ckanext.ai_translation import extra_fields, language_codes
from ckanext.ai_translation.contracts import ExtraText, TranslationRequest
from ckanext.ai_translation.localization import _, language_name
from ckanext.ai_translation.schema import active_profile

log = logging.getLogger(__name__)

# The source fields a translation request carries: CKAN's title, description and keywords.
TITLE, DESCRIPTION, KEYWORDS = "title", "notes", "tag_string"


def _source_language(profile=None):
    """The language the metadata is written in: the schema's source language, else the portal's main language. Not the
    dataset's own ``language`` field, which is the language of the data."""
    try:
        profile = profile or active_profile()
        if profile.translation_targets:
            return profile.source_language
    except Exception:
        pass
    return toolkit.config.get("ckan.locale_default") or "en"


_FLUENT_FORM_KEY = re.compile(r"^(?P<base>.+)_translated-(?P<lang>[a-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})*)$")


def normalize_fluent_form(dataset):
    """Give an unsaved ckanext-fluent form draft its plain field names.

    A fluent form posts e.g. ``title_translated-sv`` and ``title_translated-en`` instead of ``title``. The source language
    (else the first language posted) is read as ``title``. Without this, a form using fluent has nothing to translate.
    """
    main = _source_language()
    found = {}
    for key, value in dataset.items():
        match = _FLUENT_FORM_KEY.match(str(key))
        if match:
            found.setdefault(match["base"], {})[match["lang"]] = value
    if not found:
        return dataset
    normalized = dict(dataset)
    for base, values in found.items():
        if normalized.get(base):
            continue
        normalized[base] = language_codes.lookup(values, main) or next(iter(values.values()), "")
    return normalized


def _authorized_dataset(context, data_dict):
    """A saved dataset (``id``) or an unsaved form draft (``dataset``), once the caller may edit it (create it, for a new
    one).

    Only a signed-in user: a translation is a paid call counted against the user's quota, and a portal that lets anyone
    create datasets (``ckan.auth.anon_create_dataset``) would otherwise let an anonymous draft reach the AI with no quota
    at all. (A command runs as the site user, with ``ignore_auth``.)"""
    if not (context or {}).get("user") and not (context or {}).get("ignore_auth"):
        raise toolkit.NotAuthorized(_("Sign in to ask for translations."))
    dataset = data_dict.get("dataset")
    if dataset is None:
        dataset_id = data_dict.get("id")
        if not dataset_id:
            raise toolkit.ValidationError({"id": ["Missing value"]})
        toolkit.check_access("package_update", context, {"id": dataset_id})
        return toolkit.get_action("package_show")(dict(context), {"id": dataset_id})
    if not isinstance(dataset, dict):
        raise toolkit.ValidationError({"dataset": ["Must be an object"]})
    if dataset.get("id"):
        toolkit.check_access("package_update", context, {"id": dataset["id"]})
    else:
        toolkit.check_access("package_create", context, {})
    return normalize_fluent_form(dataset)


def _instructions(context, data_dict):
    """The instruction to the AI. A sysadmin may pass a draft in ``catalogue_instructions`` to try it before saving (the
    settings page's "Try the translation"); for anyone else it is refused."""
    from ckanext.ai_translation import settings

    draft = data_dict.get("catalogue_instructions")
    if draft is None:
        return settings.instructions()
    toolkit.check_access("ai_translation_settings", context, {})
    try:
        return settings.validate_instructions(draft)
    except toolkit.Invalid as error:
        raise toolkit.ValidationError({"catalogue_instructions": [error.error]})


# What CKAN allows in a tag: letters, digits, spaces, - _ and . (ckan.logic.validators.tag_name_validator).
_NOT_IN_A_TAG = re.compile(r"[^\w \-.]", re.UNICODE)


def _as_ckan_tags(keywords):
    """Keywords CKAN can save: a character a tag may not hold becomes a space (a browser test 2026-11-24: the French
    "qualité de l'air" was refused on save). The prompt asks for such keywords already; this is the last guard."""
    import unicodedata

    out = []
    for keyword in keywords or []:
        # NFC first: a decomposed é is one letter, not e and a mark that \w does not take.
        text = " ".join(_NOT_IN_A_TAG.sub(" ", unicodedata.normalize("NFC", str(keyword))).split())
        if 2 <= len(text) <= 100 and text.lower() not in {k.lower() for k in out}:   # tag_length_validator
            out.append(text)
    return out


def _clean_whitespace(text):
    """Blank space that changes nothing in the rendered Markdown, taken away: trailing spaces where no line follows, more
    than one blank line in a row, blank lines at the start and end. Two spaces before a continuing line are a line break
    in Markdown, so they stay."""
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cleaned = []
    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if not line.strip():
            cleaned.append("")
        elif not following.strip():
            cleaned.append(line.rstrip())
        else:
            cleaned.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned)).strip("\n")


def ai_translation_translate_dataset(context, data_dict):
    """Suggest translations of the title, description and keywords, and of the further fields that are on.

    ``id`` (a saved dataset) or ``dataset`` (an unsaved form draft); ``languages`` picks some of the schema's target
    languages (default all). One AI request per language, so one that fails does not take the others with it. Returns
    suggestions only; nothing is saved, and an editor approves every one.

    Each suggestion names the source field (``title``, ``notes``, ``tag_string``, or a further one), the field that holds its translations
    and the language, from the schema: the form finds the input from that (e.g. ``title_translated-en``).

    Not side-effect free: it spends money, so the API takes it only as POST. It runs here, within the same limits and the
    user's quota as a job (see jobs.py).
    """
    from ckanext.ai_translation import jobs

    spec = prepare_translation(context, data_dict)
    return jobs.run_inline(spec, (context.get("user") or "") if context else "")


def prepare_translation(context, data_dict):
    """Check access and build one request per language; return the job spec for :func:`execute_translation`."""
    dataset = _authorized_dataset(context, data_dict)
    profile = active_profile()
    if not profile.enabled:
        raise toolkit.ValidationError({"translation": [_("The metadata schema names no fields to translate.")]})
    wanted = data_dict.get("languages") or list(profile.target_languages)
    if isinstance(wanted, str):
        wanted = [part.strip() for part in wanted.split(",")]
    languages = [lang for lang in profile.target_languages if any(language_codes.same(lang, w) for w in wanted)]
    if not languages:
        raise toolkit.ValidationError({"languages": [_("None of the requested languages is a target language.")]})

    source_language = profile.source_language
    # Only the texts the schema has a multilingual field for: anything else would be a paid call whose answer is dropped.
    targets = profile.translation_targets
    title = str(rules.source_value(dataset, TITLE, source_language) or "") if TITLE in targets else ""
    description = str(rules.source_value(dataset, DESCRIPTION, source_language) or "") if DESCRIPTION in targets else ""
    keywords = rules.source_value(dataset, KEYWORDS) if KEYWORDS in targets else []
    extras = _extra_texts(dataset, profile)
    if not (title.strip() or description.strip() or keywords or extras):
        long = [c for c in extra_fields.turned_on(profile) if extra_fields.too_long(dataset, profile, c)]
        if long:
            raise toolkit.ValidationError({"translation": [
                _("'{field}' is longer than {count} characters, and is not sent to the AI.").format(
                    field=profile.label(long[0].source), count=extra_fields.MAX_LENGTH)]})
        raise toolkit.ValidationError({"translation": [
            _("There is no text in {language} to translate yet.").format(language=language_name(source_language))]})
    instructions = _instructions(context, data_dict)
    # missing_only (the catalogue's proposals): per language, only the texts with no translation there yet, and no
    # request for a language that has them all; nothing else is sent or paid for.
    missing_only = toolkit.asbool(data_dict.get("missing_only") or False)
    targets_all = dict(extra_fields.ai_targets(profile))

    def missing(source, language):
        return not missing_only or rules.is_empty(rules.language_value(dataset, targets_all.get(source, ""), language))

    requests = []
    for language in languages:
        request = TranslationRequest(
            source_language=source_language,
            target_language=language,
            title=title if missing(TITLE, language) else "",
            description=description if missing(DESCRIPTION, language) else "",
            keywords=keywords if missing(KEYWORDS, language) else [],
            fields=[extra for extra in extras if missing(extra.name, language)],
            glossary=dict(profile.translation_glossary.get(language, {})),
            instructions=profile.translation_instructions.get(language, ""),
            catalogue_instructions=instructions,
        )
        if not request.is_empty():
            requests.append(request.model_dump(mode="json"))
    return {"kind": "translate", "package_id": dataset.get("id") or "", "requests": requests,
            "sources": {TITLE: title, DESCRIPTION: description, KEYWORDS: keywords,
                        **{extra.name: extra.text for extra in extras}}}


def _extra_texts(dataset, profile):
    """The further fields that are on (extra_fields.py) and have a text in the source language. A text longer than the
    limit is left out, not cut: half a text would give a wrong translation."""
    texts = []
    for candidate in extra_fields.turned_on(profile):
        value = rules.source_value(dataset, candidate.source, profile.source_language)
        text = str(value or "").replace("\r\n", "\n").strip() if not isinstance(value, (list, dict)) else ""
        if not text or len(text) > extra_fields.MAX_LENGTH:
            continue
        texts.append(ExtraText(name=candidate.source, label=profile.label(candidate.source, translate=False)[:120], text=text,
                               markdown=candidate.markdown))
    return texts


def execute_translation(spec):
    """Run the translations for a spec from :func:`prepare_translation` (the slow part; no access checks)."""
    profile = active_profile()
    targets = dict(extra_fields.ai_targets(profile))   # the built-in three and the further fields that are on
    source_name = language_name(profile.source_language)
    sources = spec["sources"]
    try:
        client = ai.client()
    except ai.AIError as error:
        log.warning("AI translation unavailable: %s", error)
        raise toolkit.ValidationError({"ai": [str(error)]}) from error
    suggestions, failed, first_cause = [], [], None
    on = {candidate.source for candidate in extra_fields.turned_on(profile)}
    for raw in spec["requests"]:
        request = TranslationRequest.model_validate(raw)
        # A job may wait in the queue: a further field turned off since then is not sent.
        if any(f.name not in on for f in request.fields):
            request = request.model_copy(update={"fields": [f for f in request.fields if f.name in on]})
            if request.is_empty():
                continue
        language = request.target_language
        try:
            result = ai.translate(client, request)
        except ai.AIError as error:
            log.warning("Translation failed: language=%s", language)
            failed.append({"language": language, "language_label": language_name(language), "error": str(error)})
            first_cause = first_cause or error
            continue
        values = {TITLE: result.title, DESCRIPTION: _clean_whitespace(result.description),
                  KEYWORDS: _as_ckan_tags(result.keywords)}
        asked = {extra.name: extra for extra in request.fields}
        for item in getattr(result, "fields", None) or []:
            # Only a field that was asked for, once: the model's other names are dropped.
            if item.name in asked and item.name not in values:
                if len(item.text) > extra_fields.answer_limit(asked[item.name].text):
                    log.info("A translation of %s was left out: far longer than its source", item.name)
                    continue
                several_lines = asked[item.name].markdown or "\n" in asked[item.name].text
                values[item.name] = _clean_whitespace(item.text) if several_lines else " ".join(item.text.split())
        for source, target in targets.items():
            value = values.get(source)
            if value:
                suggestions.append({
                    "field": source,
                    "target_field": target,
                    "language": language,
                    "language_label": language_name(language),
                    "source_language": profile.source_language,
                    "source_language_label": source_name,
                    "label": profile.label(source),
                    "suggested_value": value,
                    "source_value": sources.get(source),
                    # A box of several lines in the form: the description, and a further field that is long or Markdown.
                    "long": source == DESCRIPTION or bool(asked.get(source) and (
                        asked[source].markdown or "\n" in asked[source].text or len(asked[source].text) > 100)),
                    "machine_translated": True,
                })
    if failed and not suggestions:
        raise toolkit.ValidationError({"ai": [failed[0]["error"]]}) from first_cause
    return {"suggestions": suggestions, "failed": failed}

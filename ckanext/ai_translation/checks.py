"""The setup check (``ckan ai-translation doctor``): what translation needs, and what is missing.

Each check says whether it is fine and, when it is not, what to do about it. Whether the AI connection can be used comes
from ckanext-ai-connector (its own page lists its checks and has a Test button). Nothing here calls the AI and no key is
ever shown.
"""

from ckan import model as ckan_model
from ckan.plugins import toolkit

from ckanext.ai_translation.localization import _, language_name

OK, WARN, ERROR = "ok", "warning", "error"


def _check(key, status, title, detail="", fix=""):
    return {"key": key, "status": status, "title": title, "detail": detail, "fix": fix}


def _database():
    from sqlalchemy import inspect

    from ckanext.ai_translation.model import TranslationProposal

    try:
        present = inspect(ckan_model.meta.engine).has_table(TranslationProposal.__tablename__)
    except Exception as error:  # the database itself is not reachable
        return _check("database", ERROR, _("Database"), str(error)[:200])
    if present:
        return _check("database", OK, _("Database"), _("The table of translation proposals exists."))
    return _check("database", ERROR, _("Database"), _("The table of translation proposals is missing."),
                  "ckan -c $CKAN_INI db upgrade -p ai_translation")


def _ai():
    from ckanext.ai_translation import ai

    reason = ai.problem()
    if reason:
        return _check("ai_connector", WARN, _("AI"), reason + " " + _("No translations can be suggested."))
    described = ai.api.describe(ai.CONSUMER, ai.TRANSLATE)   # the model chosen for translation, else the default one
    return _check("ai_connector", OK, _("AI"),
                  _("The shared AI connection is ready ({model}).").format(model=described.get("model", "")))


def _languages():
    from ckanext.ai_translation import schema

    title = _("Languages")
    try:
        profile = schema.active_profile()
    except toolkit.ValidationError as error:
        return _check("languages", ERROR, title, str(next(iter(error.error_dict.values()))[0]))
    except Exception as error:  # a schema file that cannot be read
        return _check("languages", ERROR, title, str(error)[:200])
    if not profile.enabled:
        return _check("languages", WARN, title,
                      _("The schema has no multilingual fields, so there is nothing to translate."),
                      _("Add multilingual fields (ckanext-fluent) to the schema to use them."))
    targets = ", ".join(language_name(code) for code in profile.target_languages)
    return _check("languages", OK, title, "%s -> %s" % (language_name(profile.source_language), targets))


def _fields():
    from ckanext.ai_translation import extra_fields, schema

    title = _("More fields")
    try:
        profile = schema.active_profile()
    except Exception as error:
        return _check("fields", WARN, title, str(error)[:200])
    on = [c.source for c in extra_fields.turned_on(profile)]
    unknown = extra_fields.unknown(profile)
    over = extra_fields.over_limit(profile)
    if over:
        detail_over = " " + _("Only {count} fields are translated. Left out: {fields}.").format(
            count=extra_fields.MAX_FIELDS, fields=", ".join(over))
    else:
        detail_over = ""
    detail = (_("The AI also translates: {fields}.").format(fields=", ".join(on)) if on
              else _("The AI translates the title, description and keywords only."))
    if unknown or over:
        unknown_text = (" " + _("Not multilingual text fields of the schema, left out: {fields}.").format(
            fields=", ".join(unknown))) if unknown else ""
        return _check("fields", WARN, title, detail + unknown_text + detail_over,
                      _("Correct the list on the page AI translation, More fields."))
    return _check("fields", OK, title, detail)


def _background():
    from ckanext.ai_translation import jobs, limits

    title = _("Background work")
    try:
        setting = jobs.mode()
        silences = jobs.worker_silences()
        workers = len(silences)
        redis = limits.connection()
        if redis is None:
            return _check("background", WARN, title, _("Redis is not reachable, so AI requests run in the page."),
                          _("Check CKAN's Redis settings."))
        from ckan.lib.jobs import get_queue

        waiting = len(get_queue(jobs.QUEUE))
        hits = limits.hits_today(redis)
        busy = limits.in_use(redis)
    except Exception as error:
        return _check("background", WARN, title, str(error)[:200])
    if setting == "on" and not workers:
        return _check("background", ERROR, title, _("Requests are queued but no worker is listening."),
                      "ckan -c $CKAN_INI ai-translation worker")
    detail = _("%d worker(s) listening, %d request(s) waiting, %d call(s) in progress.") % (workers, waiting, busy)
    if silences and setting != "off":
        detail += " " + (_("The worker that has been silent longest showed a sign of life %(seconds)d s ago; one silent "
                           "for more than %(limit)d s counts as gone, so a worker that died without saying so (with its "
                           "container, say) is still counted until then.")
                         % {"seconds": max(silences), "limit": jobs.ALIVE_SECONDS})
    if hits:
        names = {"rate_limited": _("the AI service limited us"), "breaker_opened": _("the AI service stopped answering"),
                 "busy": _("requests waited too long for a free place"), "user_quota": _("a person reached their limit")}
        what = ", ".join("%s: %d" % (names.get(k, k), n) for k, n in sorted(hits.items()))
        detail += " " + _("Limits reached today (%s).") % what
    if silences and max(silences) > jobs.STALE_SECONDS and setting != "off":
        return _check("background", WARN, title, detail + " " + _("A worker beats about every 45 s, so one silent "
                                                                    "this long has probably stopped."),
                      _("If it has, start it again: ckan -c $CKAN_INI ai-translation worker"))
    if hits:
        return _check("background", WARN, title, detail,
                      _("If this is common, use a stronger AI model or plan, or raise the limits."))
    if setting == "off":
        return _check("background", OK, title, _("Off: AI requests run in the page."))
    return _check("background", OK, title, detail)


def run_checks():
    """The checks, in the order a person sets things up."""
    return [_database(), _ai(), _languages(), _fields(), _background()]

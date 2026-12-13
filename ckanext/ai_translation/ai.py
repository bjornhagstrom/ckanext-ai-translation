"""The AI connection, ckanext-ai-connector's: this extension's own consumer name and purpose, so that a sysadmin can give
translation a model of its own on the AI settings page (``/ckan-admin/ai``), and the translation call itself.

The connection owns the call (the key, an own server, time limits, a second attempt after a transient failure). This module
owns what is asked (prompts.py) and the shape of the answer (contracts.py).
"""

from __future__ import annotations

import logging

from pydantic import ValidationError

try:
    from ckanext.ai_connector import api
    from ckanext.ai_connector.api import AIConfigurationError, AIError, AIResponseError
except ImportError:   # installed without its dependency (pip --no-deps): the AI is off (see problem()), the names exist
    api = None

    class AIError(RuntimeError):
        def __init__(self, message="", *, status_code=None, retryable=False):
            super().__init__(message)
            self.status_code = status_code
            self.retryable = retryable

    class AIConfigurationError(AIError):
        pass

    class AIResponseError(AIError):
        pass

log = logging.getLogger(__name__)

CONSUMER = "ai_translation"
TRANSLATE = "translate"
MIN_API = 3   # declare_purposes(..., name=...) and describe()["source"]


def declare_purposes():
    """Name the purpose and the extension for the AI settings page (called when the plugin loads)."""
    from ckanext.ai_translation.localization import _

    if api is None or getattr(api, "API_VERSION", 1) < MIN_API:
        return
    api.declare_purposes(CONSUMER, {TRANSLATE: lambda: _("Translation of metadata")}, name=lambda: _("AI translation"))


def problem():
    """Why the AI cannot be used here, as a sentence for a sysadmin, or None when it can."""
    from ckanext.ai_translation.localization import _

    if api is None:
        return _("ckanext-ai-connector, which is not installed, holds the AI connection. Install it and add ai_connector to ckan.plugins.")
    return api.unavailable_reason(min_api=MIN_API, consumer=CONSUMER, purpose=TRANSLATE)


def ready():
    return problem() is None


def settings_url():
    """The AI settings page (ckanext-ai-connector's), or "" when its plugin is not on."""
    from ckan.plugins import plugin_loaded, toolkit

    if api is None or not plugin_loaded("ai_connector"):
        return ""
    return toolkit.url_for("ai_connector.settings_page")


def client():
    """A client for translation. Raises AIConfigurationError with the reason when the AI cannot be used."""
    reason = problem()
    if reason:
        raise AIConfigurationError(reason)
    try:
        return api.client(CONSUMER, purpose=TRANSLATE)
    except AIConfigurationError as error:
        raise AIConfigurationError(str(error)) from None


def _system_message(text: str) -> list:
    """The system message, or none when the catalogue has chosen to send no instruction (services reject an empty one)."""
    return [{"role": "system", "content": text}] if text and text.strip() else []


def _failure(error) -> str:
    """What to tell the editor when a call failed: that it failed, and when the service said why, what may help."""
    from ckanext.ai_translation.localization import _

    failure = _("The AI provider could not translate the texts.")
    status = getattr(error, "status_code", None)
    if status in (500, 502, 503):
        # Busy or down at the service: say so, or the editor looks for a fault in the settings.
        return "%s %s" % (failure, _("The AI service was busy or unavailable just now; it is not the settings. Try again "
                                     "in a while."))
    if status in (408, 504):
        return "%s %s" % (failure, _("The AI service did not answer in time. A faster model, or a longer time limit on "
                                     "the AI settings page, can help."))
    if status == 429:
        return "%s %s" % (failure, _("The AI service refused more calls for now (too many calls, or the account's quota "
                                     "is used up). Try again later."))
    return failure


def translate(ai_client, request):
    """Translate metadata into another language, as a suggestion only (a ``TranslationResponse``). The client tries once
    more after a transient failure. Raises AIError with a message for the editor; never the service's own text."""
    from ckanext.ai_translation.contracts import response_model
    from ckanext.ai_translation.localization import _
    from ckanext.ai_translation.prompts import system_prompt, user_prompt

    messages = [*_system_message(system_prompt(request)), {"role": "user", "content": user_prompt(request)}]
    try:
        model = response_model(request)
        result = ai_client.structured(messages, model.model_json_schema(), name="metadata_translation",
                                      temperature=0.1)
        return model.model_validate(result.data)
    except (AIResponseError, ValidationError):
        # pydantic quotes the model's answer: not chained, so it is not printed with a traceback.
        raise AIResponseError(_("The AI provider returned an invalid translation.")) from None
    except AIConfigurationError:
        raise   # why the connection cannot be used: already a sentence for a sysadmin
    except AIError as error:
        if getattr(error, "error_type", None) == "UsageLimit":
            # Refused before sending by a daily limit (connector 0.4): its sentence says which limit and who can change
            # it, so it reaches the editor as it is (review 2026-12-13).
            raise
        # Deliberately omit the error's text, the request and the key.
        log.warning("Translation failed: status_code=%s retryable=%s", getattr(error, "status_code", None),
                    getattr(error, "retryable", False))
        raise AIError(_failure(error), status_code=getattr(error, "status_code", None),
                      retryable=bool(getattr(error, "retryable", False))) from error

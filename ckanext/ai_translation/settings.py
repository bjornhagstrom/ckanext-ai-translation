"""The instruction to the AI, which a sysadmin may change in the interface (``/ckan-admin/ai-translation``).

``ckanext.ai_translation.instructions`` is a runtime-editable CKAN option (update_config_schema): stored by CKAN's
config_option_update in the database, applied at once in every worker. Until something is saved, the server's
configuration applies, else the default text in prompts.py. A saved empty text means: send the AI no instruction.
"""

import time

from ckan import model
from ckan.plugins import toolkit

from ckanext.ai_translation.localization import _

PREFIX = "ckanext.ai_translation."
INSTRUCTIONS = "instructions"
FIELDS = "translate_fields"   # extra_fields.SETTING without the prefix
INSTRUCTIONS_MAX_LENGTH = 12000


def server_default(name=INSTRUCTIONS):
    """The value from the server's configuration (.env or the ini file), whatever the interface has saved. CKAN keeps it
    aside the first time it applies saved values (ckan.lib.app_globals._CONFIG_CACHE)."""
    from ckan.lib import app_globals

    key = PREFIX + name
    if key in app_globals._CONFIG_CACHE:
        return app_globals._CONFIG_CACHE[key] or ""
    return toolkit.config.get(key) or ""


def stored(name=INSTRUCTIONS):
    """The value saved in the interface, or None."""
    return model.get_system_info(PREFIX + name)


def validate_instructions(value):
    value = (value or "").replace("\r\n", "\n").strip()
    if len(value) > INSTRUCTIONS_MAX_LENGTH:
        raise toolkit.Invalid(_("Keep the instructions under {count} characters.").format(count=INSTRUCTIONS_MAX_LENGTH))
    return value


def default_instructions():
    """The text used when nothing is saved: the server's, else the code's."""
    from ckanext.ai_translation.prompts import DEFAULT_INSTRUCTIONS

    return (server_default() or DEFAULT_INSTRUCTIONS).strip()


def instructions():
    """The instruction in use. A saved text, even an empty one, goes before the default."""
    saved = stored()
    return saved.strip() if saved is not None else default_instructions()


def save_instructions(context, value):
    """Save the text when it differs from the default (an emptied one too); a text set back to the default is no longer
    overridden. Raises ValidationError keyed ``instructions``."""
    value = (value or "").replace("\r\n", "\n").strip()
    if value == default_instructions():
        if stored() is not None:
            reset()
        return
    try:
        toolkit.get_action("config_option_update")(context, {PREFIX + INSTRUCTIONS: value})
    except toolkit.ValidationError as error:
        raise toolkit.ValidationError({key.replace(PREFIX, ""): messages
                                       for key, messages in error.error_dict.items()})


def reset(name=INSTRUCTIONS):
    """Forget the value saved in the interface; the server's configuration (or the default) applies again."""
    from ckan.lib import app_globals

    model.delete_system_info(PREFIX + name)
    model.set_system_info("ckan.config_update", str(time.time()))
    app_globals.reset()   # puts the server's value back into the live config


def validate_fields(value):
    from ckanext.ai_translation import extra_fields

    try:
        return extra_fields.valid_setting(value)
    except ValueError as error:
        raise toolkit.Invalid(_("Not a field name: {name}").format(name=str(error)[:100]))


def save_fields(context, value, same_as_server=False):
    """Save the further fields to translate (a setting; see extra_fields.py). ``same_as_server``: the list turns on the
    same fields as the server's setting does; then nothing is saved (a saved one is forgotten), so that a later change on
    the server still applies. Raises ValidationError keyed ``translate_fields``."""
    try:
        value = validate_fields(value)
    except toolkit.Invalid as error:
        raise toolkit.ValidationError({FIELDS: [error.error]})
    if same_as_server:
        if stored(FIELDS) is not None:
            reset(FIELDS)
        return
    try:
        toolkit.get_action("config_option_update")(context, {PREFIX + FIELDS: value})
    except toolkit.ValidationError as error:
        raise toolkit.ValidationError({key.replace(PREFIX, ""): messages
                                       for key, messages in error.error_dict.items()})


def update_config_schema(schema):
    ignore_missing = toolkit.get_validator("ignore_missing")
    unicode_safe = toolkit.get_validator("unicode_safe")
    schema[PREFIX + INSTRUCTIONS] = [ignore_missing, unicode_safe, validate_instructions]
    schema[PREFIX + FIELDS] = [ignore_missing, unicode_safe, validate_fields]
    return schema

"""Authorization for the translation settings page: sysadmins only (they pass every check)."""


def ai_translation_settings(context, data_dict):
    return {"success": False}

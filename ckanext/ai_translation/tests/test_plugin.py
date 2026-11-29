"""What the plugin registers with CKAN: validators under the new names only, the languages helper, the command."""

import pytest
from ckan.plugins import toolkit

from ckanext.ai_translation import cli, schema
from ckanext.ai_translation.plugin import AITranslationPlugin, translation_languages

pytestmark = [pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector"), pytest.mark.usefixtures("with_plugins")]

NAMES = ("ai_translation_state", "ai_translation_fluent_from_core", "ai_translation_fluent_to_core",
         "ai_translation_fluent_tags_strip", "ai_translation_fluent_tags_output")


def test_the_validators_are_registered_under_the_new_names_only():
    validators = AITranslationPlugin().get_validators()
    assert set(validators) == set(NAMES)
    for name in NAMES:
        assert toolkit.get_validator(name) is validators[name]
    # The ones that take the field and schema are marked for ckanext-scheming.
    assert {n for n, v in validators.items() if getattr(v, "is_a_scheming_validator", False)} == {
        "ai_translation_state", "ai_translation_fluent_from_core", "ai_translation_fluent_to_core"}


def test_the_languages_helper_names_the_target_languages(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: schema.build_profile(
        {"dataset_fields": [{"field_name": "title_translated", "form_languages": ["en", "sv", "fi"]}]},
        source_language="en"))
    assert [language["code"] for language in translation_languages()] == ["sv", "fi"]
    assert translation_languages()[0]["label"]
    assert "ai_translation_languages" in AITranslationPlugin().get_helpers()


def test_the_languages_helper_is_empty_without_translations(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: schema.TranslationProfile())
    assert translation_languages() == []

    def broken():
        raise ValueError("no schema")
    monkeypatch.setattr(schema, "active_profile", broken)
    assert translation_languages() == []


def test_the_command_group_has_migrate_multilingual():
    (group,) = cli.get_commands()
    assert group.name == "ai-translation"
    assert "migrate-multilingual" in group.commands

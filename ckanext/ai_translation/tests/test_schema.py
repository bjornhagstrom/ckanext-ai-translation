"""The schema reader: which fields are translated, from which language, into which, and how strongly."""

from pathlib import Path

import pytest
import yaml

from ckanext.ai_translation import schema
from ckanext.ai_translation.schema import TranslationProfile, build_profile

EXAMPLE = Path(schema.__file__).parent / "examples" / "fluent_schema.yaml"

FLUENT = {"dataset_fields": [
    {"field_name": "title", "form_snippet": None},
    {"field_name": "title_translated", "label": "Titel", "preset": "fluent_core_translated",
     "form_languages": ["sv", "en"]},
    {"field_name": "notes_translated", "preset": "fluent_text", "form_languages": ["sv", "en"]},
    {"field_name": "tag_string"},
    {"field_name": "keywords_translated", "preset": "fluent_tags", "form_languages": ["en"]},
]}

SETTINGS_FIELD = {"field_name": "translation_hashes",
                  "translation_targets": {"title_translated": "title_translated",
                                          "notes_translated": "notes_translated",
                                          "keywords_translated": "tag_string"},
                  "source_language": "sv",
                  "target_languages": {"en": "required", "fi": None},
                  "translation_glossary": {"en": {"kommundel": "municipal district"}},
                  "translation_instructions": {"en": "  Use British English. "}}


class TestFromTheMultilingualFields:
    """A schema with multilingual fields needs no settings field."""

    def test_targets_and_languages_are_read_from_the_fields(self):
        profile = build_profile(FLUENT, source_language="sv")
        assert profile.translation_targets == {"title": "title_translated", "notes": "notes_translated",
                                               "tag_string": "keywords_translated"}
        assert profile.source_language == "sv"
        assert dict(profile.target_languages) == {"en": "optional"}
        assert profile.translation_state_field is None and profile.enabled

    def test_the_schemas_own_form_languages_count_for_fields_without_their_own(self):
        """A review 2026-12-13: ckanext-fluent reads form_languages from the schema too; such fields were left out."""
        fields = [{k: v for k, v in f.items() if k != "form_languages"} for f in FLUENT["dataset_fields"]]
        profile = build_profile({"form_languages": ["sv", "en"], "dataset_fields": fields}, source_language="sv")
        assert profile.translation_targets == {"title": "title_translated", "notes": "notes_translated",
                                               "tag_string": "keywords_translated"}
        assert dict(profile.target_languages) == {"en": "optional"}
        assert profile.multilingual_fields["title"] == "title_translated"
        assert profile.translation_state_field is None and profile.enabled

    def test_a_fluent_field_without_the_suffix_is_not_derived(self):
        fields = {"dataset_fields": [
            {"field_name": "title", "preset": "fluent_core_translated", "form_languages": ["sv", "en"]},
            {"field_name": "tag_string"}]}
        assert build_profile(fields, source_language="sv").translation_targets == {}

    def test_without_a_source_language_nothing_is_derived(self):
        assert not build_profile(FLUENT).enabled

    def test_the_block_sets_the_level_and_the_source(self):
        profile = build_profile(dict(FLUENT, ai_translation={"level": "required", "source": "Our guidelines"}),
                                source_language="sv")
        assert dict(profile.target_languages) == {"en": "required"}
        assert profile.translation_source == "Our guidelines"

    def test_an_unknown_level_is_optional(self):
        profile = build_profile(dict(FLUENT, ai_translation={"level": "mandatory"}), source_language="sv")
        assert dict(profile.target_languages) == {"en": "optional"}

    def test_the_other_extensions_block_is_not_read(self):
        profile = build_profile(dict(FLUENT, ai_metadata={"translation_level": "required"}),
                                source_language="sv")
        assert dict(profile.target_languages) == {"en": "optional"}


class TestFromTheSettingsField:
    def test_languages_levels_glossary_and_instructions_come_from_the_field(self):
        profile = build_profile({"dataset_fields": FLUENT["dataset_fields"] + [SETTINGS_FIELD]}, source_language="de")
        assert profile.source_language == "sv"   # the field's own wins over the portal's
        assert dict(profile.target_languages) == {"en": "required", "fi": "recommended"}
        assert profile.translation_targets["tag_string"] == "keywords_translated"
        assert profile.translation_glossary["en"]["kommundel"] == "municipal district"
        assert profile.translation_instructions == {"en": "Use British English."}
        assert profile.translation_state_field == "translation_hashes"

    @pytest.mark.ckan_config("ckan.locale_default", "pt_BR")
    def test_without_a_source_language_it_is_the_portals_language_as_fluent_writes_it(self):
        # No form_languages: ckanext-fluent's boxes are the base languages of the locales (language_codes.py).
        field = {k: v for k, v in SETTINGS_FIELD.items() if k != "source_language"}
        assert build_profile({"dataset_fields": [field]}).source_language == "pt"
        with_boxes = dict(field, form_languages=["pt-BR", "en"])
        assert build_profile({"dataset_fields": [with_boxes]}).source_language == "pt-BR"


def test_a_multilingual_field_labels_its_plain_field():
    profile = build_profile({"dataset_fields": [
        {"field_name": "title"}, {"field_name": "title_translated", "label": {"en": "Title", "sv": "Titel"}}]})
    assert profile.label("title") == "Title"
    assert profile.label("unknown") == "unknown"


def test_an_empty_profile_translates_nothing():
    assert not TranslationProfile().enabled


def test_the_example_schema_has_settings_and_new_validator_names_only():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert "metadata_assistant" not in text and "ai_metadata" not in text
    profile = build_profile(yaml.safe_load(text), source_language="en")
    assert dict(profile.target_languages) == {"sv": "recommended"}
    assert profile.translation_targets == {"title": "title_translated", "notes": "notes_translated",
                                           "tag_string": "keywords_translated"}
    validators = {name for f in yaml.safe_load(text)["dataset_fields"]
                  for key in ("validators", "output_validators") for name in str(f.get(key, "")).split()}
    assert {n for n in validators if n.startswith("ai_translation")} == {
        "ai_translation_state", "ai_translation_fluent_from_core", "ai_translation_fluent_to_core",
        "ai_translation_fluent_tags_strip", "ai_translation_fluent_tags_output"}


class TestWhichSchema:
    """The file named by ckanext.ai_translation.schema_file, else scheming's schema, else none."""

    @pytest.mark.ckan_config("ckanext.ai_translation.schema_file", str(EXAMPLE))
    @pytest.mark.ckan_config("ckan.locale_default", "en")
    def test_the_configured_file(self):
        assert schema.profile_source() == ("schema_file", str(EXAMPLE))
        profile = schema.active_profile()
        assert profile.name == "schema_file" and profile.translation_state_field == "translation_hashes"

    def test_scheming_when_no_file_is_configured(self, monkeypatch):
        monkeypatch.setattr(schema, "_scheming_schema", lambda: FLUENT)
        monkeypatch.setattr(schema, "_portal_language", lambda: "sv")
        assert schema.profile_source() == ("scheming", "")
        assert schema.active_profile().name == "scheming" and schema.active_profile().enabled

    def test_nothing_without_a_schema(self, monkeypatch):
        monkeypatch.setattr(schema, "_scheming_schema", lambda: None)
        assert schema.profile_source() == ("none", "")
        assert not schema.active_profile().enabled


def test_a_plain_label_is_translated_for_the_page_not_for_the_ai(monkeypatch):
    # "Title, engelska" on a Swedish page (a browser test 2026-11-24); the AI gets the schema's own label.
    import ckan.plugins.toolkit as toolkit

    monkeypatch.setattr(toolkit, "_", lambda text: {"Title": "Titel"}.get(text, text))
    profile = TranslationProfile(field_labels={"title": "Title"})
    assert profile.label("title") == "Titel"
    assert profile.label("title", translate=False) == "Title"


def test_a_regional_portal_language_finds_the_fluent_box_of_its_language():
    # ckan.locale_default = sv_SE, the multilingual fields have sv and en (language_codes.py, 2026-11-24): Swedish is
    # the source, not a language to translate into.
    profile = build_profile({"dataset_fields": [
        {"field_name": "title"},
        {"field_name": "title_translated", "preset": "fluent_core_translated", "form_languages": ["sv", "en"]},
    ]}, source_language="sv_SE")
    assert profile.source_language == "sv"
    assert list(profile.target_languages) == ["en"]

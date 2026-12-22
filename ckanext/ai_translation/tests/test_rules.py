"""The translation rules (missing, outdated) and the checksum validator ``ai_translation_state``."""

import hashlib
import json

import pytest

from ckanext.ai_translation.rules import (
    MISSING, OUTDATED, check_translations, source_digest, translation_state_validator)
from ckanext.ai_translation.schema import build_profile

SETTINGS_FIELD = {"field_name": "translation_hashes",
                  "translation_targets": {"title_translated": "title_translated",
                                          "notes_translated": "notes_translated",
                                          "keywords_translated": "tag_string"},
                  "source_language": "sv",
                  "target_languages": {"en": "recommended"}}
SCHEMA = {
    "ai_translation": {"source": "The sample guidelines"},
    "dataset_fields": [
        {"field_name": "title", "form_snippet": None},
        {"field_name": "title_translated", "label": "Titel", "fluent_required_language": "sv"},
        {"field_name": "notes", "form_snippet": None},
        {"field_name": "notes_translated", "label": "Beskrivning", "fluent_required_language": "sv"},
        {"field_name": "tag_string", "label": "Nyckelord"},
        {"field_name": "keywords_translated", "label": "Nyckelord (engelska)"},
        SETTINGS_FIELD,
    ],
}
PROFILE = build_profile(SCHEMA)


def schema_with(**settings):
    fields = [dict(f) for f in SCHEMA["dataset_fields"]]
    fields[-1].update(settings)
    return dict(SCHEMA, dataset_fields=fields)


def codes(dataset, profile=PROFILE):
    return {(f.field, f.code) for f in check_translations(dataset, profile)}


class TestRules:
    def test_a_missing_recommended_translation_is_information(self):
        findings = check_translations({"title": "Badplatser", "title_translated": {"sv": "Badplatser"},
                                       "notes": "Text.", "tag_string": "badplats"}, PROFILE)
        assert {(f.field, f.code) for f in findings} >= {
            ("title_translated", MISSING), ("keywords_translated", MISSING)}
        assert {f.severity for f in findings} == {"info"}
        assert {f.source for f in findings} == {"The sample guidelines"}
        title = next(f for f in findings if f.field == "title_translated")
        assert "'Titel'" in title.message and "recommended" in title.message

    def test_nothing_to_translate_gives_nothing(self):
        assert codes({"title": "", "notes": ""}) == set()

    def test_a_profile_without_languages_gives_nothing(self):
        assert check_translations({"title": "Badplatser"}, build_profile({"dataset_fields": []})) == []

    def test_form_fields_count_as_translations(self):
        assert codes({"title": "Badplatser", "title_translated-en": "Bathing sites",
                      "notes": "Text.", "notes_translated-en": "Text.",
                      "tag_string": "badplats", "keywords_translated-en": "bathing site"}) == set()

    def test_the_source_is_read_from_the_multilingual_field_when_the_plain_one_is_missing(self):
        assert ("title_translated", MISSING) in codes({"title_translated-sv": "Badplatser"})

    def test_outdated_when_the_source_changed(self):
        dataset = {
            "title": "Kommunala badplatser",
            "title_translated": {"sv": "Kommunala badplatser", "en": "Bathing sites"},
            "notes": "Text.", "notes_translated": {"sv": "Text.", "en": "Text."},
            "translation_hashes": json.dumps({
                "title_translated:en": source_digest("Badplatser"),
                "notes_translated:en": source_digest("Text."),
            }),
        }
        found = check_translations(dataset, PROFILE)
        assert {(f.field, f.code) for f in found} == {("title_translated", OUTDATED)}
        assert found[0].severity == "warning"

    def test_a_stored_checksum_without_language_is_the_first_language(self):
        dataset = {"title": "Kommunala badplatser",
                   "title_translated": {"sv": "Kommunala badplatser", "en": "Bathing sites"},
                   "translation_hashes": json.dumps({"title_translated": source_digest("Badplatser")})}
        assert ("title_translated", OUTDATED) in codes(dataset)

    def test_the_level_sets_the_severity(self):
        profile = build_profile(schema_with(target_languages={"en": "required", "fi": "recommended",
                                                              "se": "optional"}))
        findings = [f for f in check_translations({"title": "Badplatser", "notes": "Text."}, profile)
                    if f.code == MISSING and f.field == "title_translated"]
        assert sorted(f.severity for f in findings) == ["error", "info"]

    def test_the_source_is_the_profiles_name_without_one_in_the_schema(self):
        profile = build_profile({"dataset_fields": SCHEMA["dataset_fields"]}, name="scheming")
        assert {f.source for f in check_translations({"title": "Badplatser"}, profile)} == {"scheming"}

    def test_line_breaks_do_not_make_a_translation_outdated(self):
        from ckanext.ai_translation.rules import is_current

        assert source_digest("a\r\nb") == source_digest("a\nb") != source_digest("a b")
        before = hashlib.sha256(b"a\r\nb").hexdigest()[:16]   # as stored up to 0.2.1 from the web form
        assert is_current(before, "a\r\nb") and is_current(before, "a\nb") and not is_current(before, "a\nc")
        mixed = hashlib.sha256(b"a\r\nb\nc").hexdigest()[:16]   # an imported text with both kinds
        assert is_current(mixed, "a\r\nb\nc")
        profile = build_profile(SCHEMA)
        dataset = {"title": "A", "title_translated": {"sv": "A", "en": "A"}, "notes": "a\r\nb",
                   "notes_translated": {"sv": "a\r\nb", "en": "c"},
                   "translation_hashes": json.dumps({"title_translated:en": source_digest("A"), "notes_translated:en": before})}
        assert "translation_outdated" not in {f.code for f in check_translations(dataset, profile)}
        dataset["notes_translated"]["sv"] = dataset["notes"] = "a\r\nc"
        assert "translation_outdated" in {f.code for f in check_translations(dataset, profile)}

    def test_keyword_checksum_ignores_order_and_case(self):
        assert source_digest(["Badplats", "friluftsliv"]) == source_digest(["friluftsliv", "badplats"])


class TestStateValidator:
    def run(self, data, field=SETTINGS_FIELD, context=None):
        translation_state_validator(field, {})(("translation_hashes",), data, {}, context or {})
        return json.loads(data[("translation_hashes",)]) if data[("translation_hashes",)] else {}

    def test_it_keys_checksums_by_field_and_language(self):
        data = {("title",): "Badplatser",
                ("title_translated",): json.dumps({"sv": "Badplatser", "en": "Bathing sites"}),
                ("translation_hashes",): ""}
        assert self.run(data) == {"title_translated:en": source_digest("Badplatser")}

    def test_no_translation_stores_nothing(self):
        data = {("title_translated",): json.dumps({"sv": "Badplatser"}), ("translation_hashes",): "x"}
        assert self.run(data) == {} and data[("translation_hashes",)] == ""

    def test_an_unchanged_translation_keeps_its_checksum_so_a_changed_source_shows(self):
        class Package:
            extras = {"title_translated": json.dumps({"sv": "Badplatser", "en": "Bathing sites"}),
                      "translation_hashes": json.dumps({"title_translated:en": "old"})}

        data = {("title_translated",): json.dumps({"sv": "Kommunala badplatser", "en": "Bathing sites"}),
                ("translation_hashes",): ""}
        assert self.run(data, context={"package": Package()}) == {"title_translated:en": "old"}
        data[("title_translated",)] = json.dumps({"sv": "Kommunala badplatser", "en": "Municipal bathing sites"})
        assert self.run(data, context={"package": Package()}) == {
            "title_translated:en": source_digest("Kommunala badplatser")}

    def test_other_line_breaks_are_no_new_translation(self):
        """An imported text has LF, the web form sends CRLF: saving the form must not clear the warning of an outdated one."""
        class Package:
            extras = {"title_translated": json.dumps({"sv": "Ny\n\ntext", "en": "Old\n\ntext"}),
                      "translation_hashes": json.dumps({"title_translated:en": "old"})}

        data = {("title_translated",): json.dumps({"sv": "Ny\r\n\r\ntext", "en": "Old\r\n\r\ntext"}),
                ("translation_hashes",): ""}
        assert self.run(data, context={"package": Package()}) == {"title_translated:en": "old"}

    def test_a_field_without_target_languages_stores_nothing(self):
        field = {k: v for k, v in SETTINGS_FIELD.items() if k != "target_languages"}
        data = {("title_translated",): json.dumps({"sv": "Badplatser", "en": "Bathing sites"}),
                ("translation_hashes",): "x"}
        assert self.run(data, field=field) == {} and data[("translation_hashes",)] == ""

    def test_keywords_from_the_tags_and_the_form(self):
        data = {("tags", 0, "name"): "badplats", ("tags", 1, "name"): "friluftsliv",
                ("__extras",): {"keywords_translated-en": "bathing site"}, ("translation_hashes",): ""}
        assert self.run(data) == {"keywords_translated:en": source_digest(["badplats", "friluftsliv"])}

    @pytest.mark.ckan_config("ckan.locale_default", "pt_BR")
    def test_without_a_source_language_the_profile_and_the_validator_both_use_the_portals_language_as_fluent_does(self):
        # No form_languages: ckanext-fluent's boxes are the base languages of the portal's locales (pt for pt_BR), and
        # a value saved under pt_BR is still found (language_codes.py).
        field = {k: v for k, v in SETTINGS_FIELD.items() if k != "source_language"}
        assert build_profile({"dataset_fields": [{"field_name": "title"}, field]}).source_language == "pt"
        data = {("title",): "Praias", ("title_translated",): json.dumps({"pt_BR": "Praias", "en": "Beaches"}),
                ("translation_hashes",): ""}
        assert self.run(data, field=field) == {"title_translated:en": source_digest("Praias")}


def test_a_box_written_as_fluent_writes_it_is_found_for_ckan_s_code():
    # ckanext-fluent writes pt-BR, CKAN pt_BR (language_codes.py, 2026-11-24).
    from ckanext.ai_translation.rules import language_value

    draft = {"title_translated-pt-BR": "Praias", "title_translated-en": "Beaches"}
    assert language_value(draft, "title_translated", "pt_BR") == "Praias"
    assert language_value(draft, "title_translated", "sv") == ""
    assert language_value({"title_translated": {"sv": "Badplatser"}}, "title_translated", "sv_SE") == "Badplatser"


def test_a_fluent_draft_with_a_regional_box_gets_its_plain_title():
    from unittest.mock import patch

    from ckanext.ai_translation import actions

    with patch.object(actions, "_source_language", return_value="pt_BR"):
        draft = actions.normalize_fluent_form({"title_translated-en": "Beaches", "title_translated-pt-BR": "Praias"})
    assert draft["title"] == "Praias"


@pytest.mark.ckan_config("ckan.locale_default", "sv")
def test_the_source_is_the_source_language_box_not_the_portal_s_title():
    # A schema whose source is English on a Swedish portal: CKAN's own title holds the Swedish text (fluent fills it
    # from the portal's box), so it must not be sent as the English source (found in a test with Malmö's metadata).
    from ckanext.ai_translation.rules import source_value

    swedish_only = {"title": "Träd", "title_translated": {"sv": "Träd", "en": ""}}
    assert source_value(swedish_only, "title", "en") == ""
    assert source_value(dict(swedish_only, title_translated={"sv": "Träd", "en": "Trees"}), "title", "en") == "Trees"


@pytest.mark.ckan_config("ckan.locale_default", "sv_SE")
def test_the_portal_s_own_language_still_falls_back_to_the_plain_field():
    from ckanext.ai_translation.rules import source_value

    assert source_value({"title": "Träd"}, "title", "sv") == "Träd"
    assert source_value({"title": "Träd", "title_translated": {"sv": "Träd"}}, "title", "sv") == "Träd"
    assert source_value({"title_translated-sv": "Träd"}, "title", "sv") == "Träd"

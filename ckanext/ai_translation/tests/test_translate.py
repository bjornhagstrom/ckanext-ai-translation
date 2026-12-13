"""The translation: the contract with the model, the prompts, the call and the action. The AI is ckanext-ai-connector's fake
(no key, no network). Everything is a suggestion that an editor approves: nothing is saved here."""

from unittest.mock import patch

import pytest
from ckan.plugins import toolkit

from ckanext.ai_connector import testing
from ckanext.ai_translation import actions, ai, prompts
from ckanext.ai_translation.contracts import TranslationRequest, TranslationResponse
from ckanext.ai_translation.schema import build_profile

SCHEMA = {
    "dataset_fields": [
        {"field_name": "title", "form_snippet": None},
        {"field_name": "title_translated", "label": "Titel", "fluent_required_language": "sv"},
        {"field_name": "notes", "form_snippet": None},
        {"field_name": "notes_translated", "label": "Beskrivning", "fluent_required_language": "sv"},
        {"field_name": "tag_string", "label": "Nyckelord"},
        {"field_name": "keywords_translated", "label": "Nyckelord (engelska)"},
        {"field_name": "translation_hashes",
         "translation_targets": {"title_translated": "title_translated",
                                 "notes_translated": "notes_translated",
                                 "keywords_translated": "tag_string"},
         "source_language": "sv",
         "target_languages": {"en": "recommended"},
         "translation_glossary": {"en": {"kommundel": "municipal district"}},
         "translation_instructions": {"en": "Use British English."}},
    ]
}
PROFILE = build_profile(SCHEMA)
REQUEST = TranslationRequest(source_language="sv", target_language="en", title="Cykelräknare",
                             description="Timvärden.", keywords=["cycle"])


def profile_with(**settings):
    fields = [dict(f) for f in SCHEMA["dataset_fields"]]
    fields[-1].update(settings)
    return build_profile({"dataset_fields": fields})


class _Failure(RuntimeError):
    def __init__(self, status, text="failed"):
        super().__init__(text)
        self.status_code = status


# --- the contract and the prompts ----------------------------------------------------------------------------------------

def test_the_model_must_answer_every_field():
    """Without `required` in the schema, a model answered with the title only."""
    assert sorted(TranslationResponse.model_json_schema()["required"]) == ["description", "keywords", "title"]


def test_empty_keywords_are_dropped_and_an_empty_request_is_empty():
    assert TranslationRequest(source_language="sv", target_language="en", keywords=[" a ", "", "  "]).keywords == ["a"]
    assert TranslationRequest(source_language="sv", target_language="en", title="  ").is_empty()


def test_the_instruction_gets_the_language_names_put_in():
    prompt = prompts.system_prompt(REQUEST)
    assert "from Swedish into\nEnglish" in prompt and "{source}" not in prompt
    own = REQUEST.model_copy(update={"catalogue_instructions": "Translate {source} to {target} formally."})
    assert prompts.system_prompt(own) == "Translate Swedish to English formally."
    assert prompts.system_prompt(REQUEST.model_copy(update={"catalogue_instructions": "  "})) == ""


def test_the_default_keeps_the_meaning_and_writes_real_letters():
    text = " ".join(prompts.DEFAULT_INSTRUCTIONS.split())
    assert "Translate, do not improve" in text
    assert "own letters" in text and '"ue" for "ü"' in text


def test_the_material_carries_guidance_glossary_and_texts_not_the_instruction():
    request = REQUEST.model_copy(update={"glossary": {"kommundel": "municipal district"}, "instructions": "Be brief.",
                                         "catalogue_instructions": "SECRET-INSTRUCTION"})
    text = prompts.user_prompt(request)
    assert "Instructions from the catalogue:\nBe brief." in text
    assert "- kommundel: municipal district" in text and '"Cykelräknare"' in text
    assert "SECRET-INSTRUCTION" not in text


# --- the call --------------------------------------------------------------------------------------------------------------

def test_translate_uses_the_prompts_and_validates():
    fake = testing.fake_client([{"title": "Bathing sites", "description": "", "keywords": []}])
    result = ai.translate(fake, TranslationRequest(source_language="sv", target_language="en", title="Badplatser",
                                                   glossary={"kommundel": "municipal district"}))
    assert result.title == "Bathing sites"
    system, user = fake.calls[0].messages
    assert "Translate, do not improve" in system["content"]
    assert "kommundel: municipal district" in user["content"]
    assert (fake.calls[0].kind, fake.calls[0].name, fake.calls[0].temperature) == ("structured", "metadata_translation", 0.1)


def test_no_instruction_sends_no_system_message():
    fake = testing.fake_client([{"title": "X", "description": "", "keywords": []}])
    ai.translate(fake, REQUEST.model_copy(update={"catalogue_instructions": ""}))
    assert [m["role"] for m in fake.calls[0].messages] == ["user"]


@pytest.mark.parametrize("answer", [{"title": "X"}, {"oops": 1}, "not json"])
def test_an_incomplete_or_invalid_answer_is_rejected(answer):
    with pytest.raises(ai.AIResponseError) as raised:
        ai.translate(testing.fake_client([answer]), REQUEST)
    assert str(raised.value) == "The AI provider returned an invalid translation."


def test_a_transient_failure_is_tried_once_more():
    fake = testing.fake_client([_Failure(503), {"title": "Cycle counters", "description": "Hourly values.",
                                                "keywords": ["cycle"]}])
    assert ai.translate(fake, REQUEST).title == "Cycle counters"
    assert len(fake.calls) == 2


def test_a_daily_limit_reaches_the_editor_in_its_own_words():
    # Connector 0.4 refuses a call before sending it when a daily limit is reached (review 2026-12-13).
    refused = "The portal's daily limit of AI calls is reached."
    with pytest.raises(ai.AIError) as error:
        ai.translate(testing.fake_client([ai.AIError(refused, error_type="UsageLimit")]), REQUEST)
    assert str(error.value) == refused


def test_a_failure_says_so_without_the_cause(caplog):
    with pytest.raises(ai.AIError) as raised:
        ai.translate(testing.fake_client([_Failure(401, "key sk-secret rejected")]), REQUEST)
    assert str(raised.value) == "The AI provider could not translate the texts."
    assert "sk-secret" not in caplog.text


@pytest.mark.parametrize("status, words", [(503, "busy or unavailable"), (408, "faster model"), (429, "quota")])
def test_a_busy_service_a_timeout_or_a_quota_is_named(status, words):
    with pytest.raises(ai.AIError) as raised:
        ai.translate(testing.fake_client([_Failure(status), _Failure(status)]), REQUEST)
    assert words in str(raised.value)


# --- the action --------------------------------------------------------------------------------------------------------------

@pytest.fixture
def profile(monkeypatch):
    monkeypatch.setattr(actions, "active_profile", lambda: PROFILE)
    return PROFILE


@pytest.fixture
def draft(monkeypatch):
    """The dataset the action gets once access is checked (the access checks themselves are in test_settings.py)."""
    dataset = {"title": "Badplatser", "notes": "Kommunens badplatser.", "tag_string": "badplats, friluftsliv",
               "private": True, "information_owner": "Intern uppgift"}
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: dict(dataset))
    return dataset


def test_sends_only_the_source_texts_and_names_the_target_fields(ai_connector_fake, profile, draft):
    ai_connector_fake.answers = [{"title": "Bathing sites", "description": "The municipality's bathing sites.\n\n\n",
                                  "keywords": ["bathing site", "outdoor recreation"]}]
    result = actions.ai_translation_translate_dataset({}, {"dataset": {}})

    assert ai_connector_fake.purposes == ["translate"]   # its own purpose
    user = ai_connector_fake.calls[0].messages[-1]["content"]
    assert "Badplatser" in user and "Use British English." in user and "kommundel" in user
    assert "Intern uppgift" not in user   # nothing but the texts to translate
    by_target = {s["target_field"]: s for s in result["suggestions"]}
    assert by_target["title_translated"]["suggested_value"] == "Bathing sites"
    assert by_target["notes_translated"]["suggested_value"] == "The municipality's bathing sites."
    assert by_target["keywords_translated"]["suggested_value"] == ["bathing site", "outdoor recreation"]
    assert all(s["machine_translated"] for s in result["suggestions"])
    # The original travels with each suggestion, for comparison.
    assert by_target["title_translated"]["source_value"] == "Badplatser"
    assert by_target["keywords_translated"]["source_value"] == ["badplats", "friluftsliv"]
    assert by_target["title_translated"]["language"] == "en" and by_target["title_translated"]["label"] == "Titel"
    assert result["failed"] == []


def test_the_request_carries_the_saved_instruction(ai_connector_fake, profile, draft):
    ai_connector_fake.answers = [{"title": "X", "description": "", "keywords": []}]
    spec = actions.prepare_translation({}, {"dataset": {}})
    assert spec["requests"][0]["catalogue_instructions"] == prompts.DEFAULT_INSTRUCTIONS.strip()
    assert spec["requests"][0]["glossary"] == {"kommundel": "municipal district"}


def test_nothing_to_translate_is_a_clear_error(monkeypatch, profile):
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {"title": "", "notes": ""})
    with pytest.raises(toolkit.ValidationError) as raised:
        actions.ai_translation_translate_dataset({}, {"dataset": {}})
    assert "to translate yet" in str(raised.value.error_dict["translation"][0])


def test_a_schema_that_translates_nothing_is_a_clear_error(monkeypatch, draft):
    monkeypatch.setattr(actions, "active_profile", lambda: build_profile({"dataset_fields": []}))
    with pytest.raises(toolkit.ValidationError) as raised:
        actions.ai_translation_translate_dataset({}, {"dataset": {}})
    assert "translation" in raised.value.error_dict


def test_a_language_that_is_not_a_target_is_refused(profile, draft):
    with pytest.raises(toolkit.ValidationError) as raised:
        actions.ai_translation_translate_dataset({}, {"dataset": {}, "languages": ["de"]})
    assert "languages" in raised.value.error_dict


def test_a_provider_failure_is_a_safe_error(ai_connector_fake, profile, draft):
    ai_connector_fake.answers = [_Failure(401, "key sk-secret rejected")]
    with pytest.raises(toolkit.ValidationError) as raised:
        actions.ai_translation_translate_dataset({}, {"dataset": {}})
    assert raised.value.error_dict["ai"] == ["The AI provider could not translate the texts."]


def test_one_request_per_language_and_a_failure_stays_with_its_language(ai_connector_fake, monkeypatch, draft):
    monkeypatch.setattr(actions, "active_profile",
                        lambda: profile_with(target_languages={"en": "recommended", "fi": "recommended"}))

    def answer(call):
        if "Finnish" in call.messages[-1]["content"]:
            return _Failure(400, "no capacity")
        return {"title": "Bathing sites", "description": "", "keywords": []}

    ai_connector_fake.answers = answer
    result = actions.ai_translation_translate_dataset({}, {"dataset": {}})
    assert [s["language"] for s in result["suggestions"]] == ["en"]
    assert result["failed"][0]["language"] == "fi"
    assert result["failed"][0]["error"] == "The AI provider could not translate the texts."


def test_some_languages_can_be_picked(ai_connector_fake, monkeypatch, draft):
    monkeypatch.setattr(actions, "active_profile",
                        lambda: profile_with(target_languages={"en": "recommended", "fi": "recommended"}))
    ai_connector_fake.answers = [{"title": "Uimapaikat", "description": "", "keywords": []}]
    result = actions.ai_translation_translate_dataset({}, {"dataset": {}, "languages": ["fi"]})
    assert {s["language"] for s in result["suggestions"]} == {"fi"} and len(ai_connector_fake.calls) == 1


def test_without_a_usable_connection_the_action_answers_with_the_reason(monkeypatch, profile, draft):
    monkeypatch.setattr(ai, "problem", lambda: "The AI is not set up.")
    with pytest.raises(toolkit.ValidationError) as raised:
        actions.ai_translation_translate_dataset({}, {"dataset": {}})
    assert raised.value.error_dict["ai"] == ["The AI is not set up."]


# --- a fluent form draft -----------------------------------------------------------------------------------------------------

@patch.object(actions.toolkit, "config", {"ckan.locale_default": "sv"})
def test_the_main_language_of_a_fluent_draft_becomes_the_plain_field():
    with patch.object(actions, "active_profile", side_effect=RuntimeError):
        out = actions.normalize_fluent_form({"title_translated-sv": "Badplatser", "title_translated-en": "Bathing sites",
                                             "notes_translated-sv": "Text.", "tag_string": "badplats"})
    assert (out["title"], out["notes"], out["tag_string"]) == ("Badplatser", "Text.", "badplats")


@patch.object(actions.toolkit, "config", {"ckan.locale_default": "sv"})
def test_plain_fields_win_and_non_fluent_drafts_are_untouched():
    with patch.object(actions, "active_profile", side_effect=RuntimeError):
        assert actions.normalize_fluent_form({"title": "A"}) == {"title": "A"}
        assert actions.normalize_fluent_form({"title": "A", "title_translated-sv": "B"})["title"] == "A"


def test_the_description_loses_only_blank_space_that_changes_nothing():
    assert actions._clean_whitespace("\n\nA  \nB\n\n\n\nC   \n\n") == "A  \nB\n\nC"


def test_languages_may_be_given_as_text(ai_connector_fake, monkeypatch, draft):
    monkeypatch.setattr(actions, "active_profile",
                        lambda: profile_with(target_languages={"en": "recommended", "fi": "recommended", "de": "optional"}))
    spec = actions.prepare_translation({}, {"dataset": {}, "languages": "fi, de"})
    assert [r["target_language"] for r in spec["requests"]] == ["fi", "de"]


def test_a_source_text_only_in_the_multilingual_field_is_translated(monkeypatch, profile):
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "title_translated": {"sv": "Badplatser", "en": ""}, "notes_translated": '{"sv": "Text."}'})
    request = actions.prepare_translation({}, {"dataset": {}})["requests"][0]
    assert (request["title"], request["description"]) == ("Badplatser", "Text.")


def test_a_text_without_a_multilingual_field_is_not_sent(monkeypatch):
    """Only title_translated in the schema: a description alone is nothing to translate (no paid call to drop)."""
    monkeypatch.setattr(actions, "active_profile", lambda: build_profile(
        {"dataset_fields": [{"field_name": "title_translated", "form_languages": ["sv", "en"]}]}, source_language="sv"))
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {"notes": "Bara en beskrivning."})
    with pytest.raises(toolkit.ValidationError) as raised:
        actions.prepare_translation({}, {"dataset": {}})
    assert "translation" in raised.value.error_dict

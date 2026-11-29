"""Further fields for the AI to translate (extra_fields.py): which ones can be, which ones are on, what is sent and what
comes back. The AI is ckanext-ai-connector's fake (no key, no network)."""

import json

import pytest
from ckan.plugins import toolkit

from ckanext.ai_translation import actions, extra_fields, proposals
from ckanext.ai_translation.contracts import TranslationRequest, TranslationResponse, response_model
from ckanext.ai_translation.schema import build_profile

# The action reads its settings (instructions, glossary) from system_info, so the tests need CKAN's tables; a fresh test
# database such as CI's has none until clean_db creates them.
pytestmark = pytest.mark.usefixtures("clean_db")


def schema(*extra):
    fields = [{"field_name": "title_translated", "preset": "fluent_core_translated", "form_languages": ["sv", "en"]},
              {"field_name": "notes_translated", "preset": "fluent_markdown", "form_languages": ["sv", "en"]},
              {"field_name": "keywords_translated", "preset": "fluent_tags", "form_languages": ["sv", "en"]},
              {"field_name": "tag_string"}]
    return build_profile({"dataset_fields": fields + list(extra)}, source_language="sv")


PROVENANCE = {"field_name": "provenance_translated", "label": {"en": "Provenance", "sv": "Ursprung"},
              "preset": "fluent_markdown", "form_languages": ["sv", "en"]}
NOTE = {"field_name": "usage_note_translated", "label": "Usage note", "preset": "fluent_text",
        "form_languages": ["sv", "en"]}
TAGS = {"field_name": "subjects_translated", "preset": "fluent_tags", "form_languages": ["sv", "en"]}


def test_the_further_fields_are_the_multilingual_ones_besides_the_three():
    found = extra_fields.candidates(schema(PROVENANCE, NOTE, TAGS))
    assert [(c.source, c.target, c.markdown, c.usable, c.reason) for c in found] == [
        ("provenance", "provenance_translated", True, True, ""),
        ("usage_note", "usage_note_translated", False, True, "")]


def test_a_second_list_is_no_further_field():
    """A fluent_tags field is translated from the keywords, so it is never a further text field."""
    profile = schema(TAGS)
    assert extra_fields.candidates(profile) == []


def test_a_list_named_by_the_settings_field_cannot_be_ticked():
    profile = build_profile({"dataset_fields": [
        {"field_name": "subjects_translated", "preset": "fluent_tags"},
        {"field_name": "state", "translation_targets": {"subjects_translated": "subjects"},
         "target_languages": {"en": "recommended"}}]}, source_language="sv")
    (found,) = extra_fields.candidates(profile)
    assert (found.source, found.usable, found.reason) == ("subjects", False, "list")


def test_with_a_settings_field_the_other_multilingual_fields_are_further_fields_too():
    """Our example schema and the portal's name three targets in a settings field; a field outside it still counts."""
    profile = build_profile({"dataset_fields": [
        {"field_name": "title_translated", "preset": "fluent_core_translated", "form_languages": ["sv", "en"]},
        {"field_name": "notes_translated", "preset": "fluent_core_translated", "form_snippet": "fluent_markdown.html",
         "form_languages": ["sv", "en"]},
        {"field_name": "tag_string"},
        dict(PROVENANCE, preset="fluent_core_translated", form_snippet="fluent_markdown.html", ai_translate=True),
        {"field_name": "translation_hashes",
         "translation_targets": {"title_translated": "title_translated", "notes_translated": "notes_translated"},
         "source_language": "sv", "target_languages": {"en": "recommended"}}]}, source_language="sv")
    (found,) = extra_fields.turned_on(profile, "")
    assert (found.source, found.target, found.markdown) == ("provenance", "provenance_translated", True)
    assert dict(extra_fields.ai_targets(profile, ""))["provenance"] == "provenance_translated"


def test_nothing_is_on_until_the_portal_says_so():
    assert extra_fields.turned_on(schema(PROVENANCE, NOTE), "") == []


def test_the_schema_s_mark_turns_a_field_on_and_the_setting_goes_before_it():
    profile = schema(dict(PROVENANCE, ai_translate=True), NOTE)
    assert [c.source for c in extra_fields.turned_on(profile, "")] == ["provenance"]
    assert [c.source for c in extra_fields.turned_on(profile, "usage_note")] == ["usage_note"]
    assert extra_fields.turned_on(profile, "none") == []


def test_names_that_are_no_further_text_field_are_left_out_and_reported():
    profile = schema(PROVENANCE)
    assert [c.source for c in extra_fields.turned_on(profile, "title nothing provenance")] == ["provenance"]
    assert extra_fields.unknown(profile, "title nothing provenance") == ["title", "nothing"]


def test_at_most_eight():
    many = [{"field_name": "f%d_translated" % i, "form_languages": ["sv", "en"]} for i in range(10)]
    profile = schema(*many)
    setting = " ".join("f%d" % i for i in range(10))
    assert len(extra_fields.turned_on(profile, setting)) == extra_fields.MAX_FIELDS


def test_the_setting_is_names_or_none():
    assert extra_fields.valid_setting("provenance, usage_note") == "provenance usage_note"
    assert extra_fields.valid_setting("NONE") == "none"
    assert extra_fields.valid_setting("") == ""
    with pytest.raises(ValueError):
        extra_fields.valid_setting("provenance <b>")


def test_the_ai_translates_the_three_and_what_is_on():
    profile = schema(PROVENANCE, NOTE)
    assert dict(extra_fields.ai_targets(profile, "provenance")) == {
        "title": "title_translated", "notes": "notes_translated", "tag_string": "keywords_translated",
        "provenance": "provenance_translated"}


# --- the contract --------------------------------------------------------------------------------------------------------

def test_without_further_fields_the_answer_s_schema_is_unchanged():
    plain = TranslationRequest(source_language="sv", target_language="en", title="A")
    assert response_model(plain) is TranslationResponse
    with_fields = TranslationRequest(source_language="sv", target_language="en",
                                     fields=[{"name": "provenance", "text": "Från kommunen."}])
    assert sorted(response_model(with_fields).model_json_schema()["required"]) == [
        "description", "fields", "keywords", "title"]
    assert not with_fields.is_empty()


# --- the action ----------------------------------------------------------------------------------------------------------

@pytest.fixture
def setup(monkeypatch):
    profile = schema(PROVENANCE, NOTE)
    monkeypatch.setattr(actions, "active_profile", lambda: profile)
    monkeypatch.setattr(extra_fields, "configured", lambda: "provenance usage_note")
    dataset = {"title_translated": {"sv": "Badplatser"}, "notes_translated": {"sv": ""},
               "provenance_translated": {"sv": "Insamlat av **kommunen**.\n\nVarje sommar."},
               "usage_note_translated": {"sv": "Fri   att använda."}, "secret": "Intern uppgift"}
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: dict(dataset))
    return profile


def test_the_further_fields_are_sent_and_come_back_as_suggestions(ai_connector_fake, setup):
    ai_connector_fake.answers = [{"title": "Bathing sites", "description": "", "keywords": [],
                                  "fields": [{"name": "provenance", "text": "Collected by the **municipality**.\n\n\n"
                                                                            "Every summer."},
                                             {"name": "usage_note", "text": "Free  to\nuse."},
                                             {"name": "secret", "text": "Not asked for"}]}]
    result = actions.ai_translation_translate_dataset({}, {"dataset": {}})

    call = ai_connector_fake.calls[0]
    assert "fields" in call.schema["required"]
    user = call.messages[-1]["content"]
    assert "Insamlat av **kommunen**" in user and "Intern uppgift" not in user
    sent = json.loads(user[user.index("{"):])["fields"]
    assert [(f["name"], f["markdown"]) for f in sent] == [("provenance", True), ("usage_note", False)]
    by_target = {s["target_field"]: s for s in result["suggestions"]}
    assert by_target["provenance_translated"]["suggested_value"] == "Collected by the **municipality**.\n\nEvery summer."
    assert by_target["provenance_translated"]["long"] is True
    assert by_target["provenance_translated"]["label"] == "Provenance"
    assert by_target["usage_note_translated"]["suggested_value"] == "Free to use."   # one line, like its source
    assert by_target["usage_note_translated"]["long"] is False
    assert "secret" not in {s["field"] for s in result["suggestions"]}


def test_a_field_alone_is_something_to_translate(ai_connector_fake, monkeypatch, setup):
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "provenance_translated": {"sv": "Från kommunen."}})
    request = actions.prepare_translation({}, {"dataset": {}})["requests"][0]
    assert [f["name"] for f in request["fields"]] == ["provenance"]


def test_a_text_over_the_limit_is_left_out_not_cut(monkeypatch, setup):
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "title_translated": {"sv": "T"}, "provenance_translated": {"sv": "x" * (extra_fields.MAX_LENGTH + 1)}})
    request = actions.prepare_translation({}, {"dataset": {}})["requests"][0]
    assert request["fields"] == []


def test_a_field_that_is_off_is_not_sent(monkeypatch, setup):
    monkeypatch.setattr(extra_fields, "configured", lambda: "none")
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "provenance_translated": {"sv": "Från kommunen."}})
    with pytest.raises(toolkit.ValidationError):
        actions.prepare_translation({}, {"dataset": {}})


def test_the_catalogue_asks_the_ai_only_for_what_it_translates(monkeypatch):
    """A missing translation in a field that is off is the editors' to write: no AI call for it."""
    fields = [{"field_name": "title_translated", "form_languages": ["sv", "en"]}, PROVENANCE]
    profile = build_profile({"dataset_fields": fields, "ai_translation": {"level": "recommended"}}, source_language="sv")
    dataset = {"title_translated": {"sv": "Badplatser", "en": "Bathing sites"},
               "provenance_translated": {"sv": "Från kommunen."}}
    monkeypatch.setattr(extra_fields, "configured", lambda: "none")
    assert not proposals.needs_translation(dataset, profile)
    monkeypatch.setattr(extra_fields, "configured", lambda: "provenance")
    assert proposals.needs_translation(dataset, profile)


def test_a_field_over_the_limit_is_named_and_not_a_reason_for_an_ai_call(monkeypatch):
    many = [{"field_name": "f%d_translated" % i, "form_languages": ["sv", "en"]} for i in range(10)]
    profile = schema(*many)
    assert extra_fields.over_limit(profile, " ".join("f%d" % i for i in range(10))) == ["f8", "f9"]
    fields = [{"field_name": "title_translated", "form_languages": ["sv", "en"]}, PROVENANCE]
    profile = build_profile({"dataset_fields": fields, "ai_translation": {"level": "recommended"}}, source_language="sv")
    monkeypatch.setattr(extra_fields, "configured", lambda: "provenance")
    long_text = {"title_translated": {"sv": "T", "en": "T"},
                 "provenance_translated": {"sv": "x" * (extra_fields.MAX_LENGTH + 1)}}
    assert not proposals.needs_translation(long_text, profile)


def test_a_text_too_long_is_said_when_nothing_else_is_left(monkeypatch, setup):
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "provenance_translated": {"sv": "x" * (extra_fields.MAX_LENGTH + 1)}})
    with pytest.raises(toolkit.ValidationError) as raised:
        actions.prepare_translation({}, {"dataset": {}})
    assert "5000" in str(raised.value.error_dict["translation"][0])


def test_a_long_one_line_text_gets_a_big_box_and_a_name_answered_twice_counts_once(ai_connector_fake, monkeypatch,
                                                                                     setup):
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "usage_note_translated": {"sv": "Fri att använda " * 10}})
    ai_connector_fake.answers = [{"title": "", "description": "", "keywords": [],
                                  "fields": [{"name": "usage_note", "text": "Free to use."},
                                             {"name": "usage_note", "text": "Second answer."}]}]
    (suggestion,) = actions.ai_translation_translate_dataset({}, {"dataset": {}})["suggestions"]
    assert (suggestion["suggested_value"], suggestion["long"]) == ("Free to use.", True)


def test_a_field_name_the_request_does_not_take_cannot_be_ticked():
    profile = schema({"field_name": "a.b_translated", "form_languages": ["sv", "en"]})
    (found,) = extra_fields.candidates(profile)
    assert (found.usable, found.reason) == (False, "name")


# --- a review (2026-11-23) -----------------------------------------------------------------------------------------------

def test_a_field_turned_off_while_the_job_waited_is_not_sent(ai_connector_fake, monkeypatch, setup):
    spec = actions.prepare_translation({}, {"dataset": {}})
    assert [f["name"] for f in spec["requests"][0]["fields"]] == ["provenance", "usage_note"]
    monkeypatch.setattr(extra_fields, "configured", lambda: "usage_note")   # provenance turned off meanwhile
    ai_connector_fake.answers = [{"title": "Bathing sites", "description": "", "keywords": [],
                                  "fields": [{"name": "usage_note", "text": "Free to use."}]}]
    actions.execute_translation(spec)
    assert "kommunen" not in ai_connector_fake.calls[0].messages[-1]["content"]


def test_the_catalogue_asks_per_language_only_for_what_is_missing(monkeypatch):
    fields = [{"field_name": "title_translated", "form_languages": ["sv", "en", "de"]},
              dict(PROVENANCE, form_languages=["sv", "en", "de"])]
    profile = build_profile({"dataset_fields": fields}, source_language="sv")
    monkeypatch.setattr(actions, "active_profile", lambda: profile)
    monkeypatch.setattr(extra_fields, "configured", lambda: "provenance")
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "title_translated": {"sv": "Badplatser", "en": "", "de": "Badestellen"},
        "provenance_translated": {"sv": "Från kommunen.", "en": "From the municipality.", "de": ""}})
    requests = actions.prepare_translation({}, {"id": "x", "missing_only": True})["requests"]
    by_language = {r["target_language"]: (r["title"], [f["name"] for f in r["fields"]]) for r in requests}
    assert by_language == {"en": ("Badplatser", []), "de": ("", ["provenance"])}
    everything = actions.prepare_translation({}, {"id": "x"})["requests"]
    assert [(r["title"], len(r["fields"])) for r in everything] == [("Badplatser", 1), ("Badplatser", 1)]


def test_a_translation_far_longer_than_its_source_is_left_out(ai_connector_fake, monkeypatch, setup):
    monkeypatch.setattr(actions, "_authorized_dataset", lambda context, data_dict: {
        "usage_note_translated": {"sv": "Fri."}})
    ai_connector_fake.answers = [{"title": "", "description": "", "keywords": [],
                                  "fields": [{"name": "usage_note", "text": "x" * 20000}]}]
    assert actions.ai_translation_translate_dataset({}, {"dataset": {}})["suggestions"] == []


def test_a_proposal_is_out_of_date_when_a_further_field_s_source_changed():
    """With a settings field the digest covers only the fields it names; a further field outside it is checked too."""
    profile = build_profile({"dataset_fields": [
        {"field_name": "title_translated", "form_languages": ["sv", "en"]}, PROVENANCE,
        {"field_name": "state", "translation_targets": {"title_translated": "title_translated"},
         "source_language": "sv", "target_languages": {"en": "recommended"}}]}, source_language="sv")
    assert "provenance" not in profile.translation_targets
    suggestion = {"field": "provenance", "target_field": "provenance_translated", "language": "en",
                  "source_value": "Från kommunen.", "suggested_value": "From the municipality."}
    unchanged = {"provenance_translated": {"sv": "Från  kommunen."}}
    changed = {"provenance_translated": {"sv": "Från regionen."}}
    assert not proposals._source_changed(unchanged, [suggestion], profile)
    assert proposals._source_changed(changed, [suggestion], profile)


# --- the review of the fixes (2026-11-23): the checks are made where they matter ------------------------------------------

def _settings_profile():
    return build_profile({"dataset_fields": [
        {"field_name": "title_translated", "form_languages": ["sv", "en"]}, PROVENANCE,
        {"field_name": "state", "translation_targets": {"title_translated": "title_translated"},
         "source_language": "sv", "target_languages": {"en": "recommended"}}]}, source_language="sv")


class _Item:
    def __init__(self, suggestions):
        from ckanext.ai_translation.model import PENDING
        import datetime
        self.id, self.package_id, self.status, self.source_digest = "p-1", "d-1", PENDING, ""
        self.suggestions, self.created = json.dumps(suggestions), datetime.datetime(2026, 11, 23)


def _stale_setup(monkeypatch):
    profile = _settings_profile()
    old = {"title_translated": {"sv": "Badplatser"}, "provenance_translated": {"sv": "Från kommunen."}}
    now = {"title_translated": {"sv": "Badplatser"}, "provenance_translated": {"sv": "Från regionen."}}
    item = _Item([{"field": "provenance", "target_field": "provenance_translated", "language": "en",
                   "source_value": "Från kommunen.", "suggested_value": "From the municipality.", "current_value": ""}])
    item.source_digest = proposals.digest_of(old, profile)
    assert item.source_digest == proposals.digest_of(now, profile)   # the digest does not see the further field
    monkeypatch.setattr(proposals, "active_profile", lambda: profile)
    return item, now


def test_applying_a_proposal_whose_further_field_s_source_changed_is_refused(monkeypatch):
    item, now = _stale_setup(monkeypatch)
    patched = []

    class Session:
        def get(self, model, pid): return item
        def commit(self): pass
        def rollback(self): pass

    monkeypatch.setattr(proposals.ckan_model, "Session", Session())
    monkeypatch.setattr(proposals, "_editable", lambda user, package_id: dict(now, id="d-1"))
    monkeypatch.setattr(proposals.toolkit, "get_action", lambda name: lambda context, data: patched.append(data))
    with pytest.raises(proposals.ProposalError):
        proposals.apply("editor", "p-1")
    assert patched == [] and item.status == proposals.STALE


def test_the_form_does_not_offer_a_proposal_whose_further_field_s_source_changed(monkeypatch):
    from ckanext.ai_translation import form, schema as schema_module

    item, now = _stale_setup(monkeypatch)
    monkeypatch.setattr(schema_module, "active_profile", proposals.active_profile)
    monkeypatch.setattr(form, "_proposals_table_exists", lambda: True)
    monkeypatch.setattr(proposals, "latest", lambda package_id: item)
    monkeypatch.setattr(form.toolkit, "get_action", lambda name: lambda context, data: dict(now, id="d-1"))
    assert form.pending_proposal("d-1", user="editor") is None


def test_the_catalogue_asks_for_all_translations_only_with_include_outdated(monkeypatch):
    asked = []
    monkeypatch.setattr(proposals, "_translate",
                        lambda context, dataset_id, missing_only=True: asked.append(missing_only) or {"suggestions": []})
    proposals.propose({}, {"id": "d-1"}, profile=schema(), include_outdated=True)
    proposals.propose({}, {"id": "d-1"}, profile=schema())
    assert asked == [False, True]


def test_with_a_settings_field_a_missing_translation_of_a_further_field_makes_a_candidate(monkeypatch):
    profile = _settings_profile()
    monkeypatch.setattr(extra_fields, "configured", lambda: "provenance")
    dataset = {"title_translated": {"sv": "Badplatser", "en": "Bathing sites"},
               "provenance_translated": {"sv": "Från kommunen."}}
    assert proposals.needs_translation(dataset, profile)
    dataset["provenance_translated"]["en"] = "From the municipality."
    assert not proposals.needs_translation(dataset, profile)


def test_with_further_fields_the_prompt_asks_for_every_text_and_keywords_are_tags_ckan_can_save():
    # A browser test 2026-11-24: with a further field the model gave title and description back untranslated, and the
    # French "qualité de l'air" was refused on save.
    from ckanext.ai_translation import actions, prompts
    from ckanext.ai_translation.contracts import ExtraText, TranslationRequest

    request = TranslationRequest(source_language="en", target_language="sv", title="Walking", description="How often",
                                 keywords=["walking"], fields=[ExtraText(name="usage_note", label="Usage note",
                                                                         text="Provisional.", markdown=False)])
    prompt = prompts.user_prompt(request)
    assert "Translate every text: the title, the description, each keyword" in prompt
    assert "Never give back a text in the source language." in prompt
    assert actions._as_ckan_tags(["qualité de l'air", "dioxyde d’azote", "air", "Air", "  ", "C#", "x" * 101,
                                  "qualite\u0301"]) == ["qualité de l air", "dioxyde d azote", "air", "qualité"]

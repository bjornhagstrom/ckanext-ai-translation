"""The instruction to the AI (``ckanext.ai_translation.instructions``), the settings page /ckan-admin/ai-translation, and who
may use the page and the action: the page only sysadmins, the action only those who may edit the dataset."""

import re

import pytest
from ckan import model
from ckan.plugins import toolkit
from ckan.tests import factories

from ckanext.ai_translation import actions, prompts, settings
from ckanext.ai_translation.schema import build_profile

pytestmark = [pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector"),
              pytest.mark.usefixtures("with_plugins", "clean_db")]

KEY = "ckanext.ai_translation.instructions"
OWN = "Translate {source} into {target}, formally."
PAGE = "/ckan-admin/ai-translation"
PROFILE = build_profile({"dataset_fields": [{"field_name": "title_translated", "form_languages": ["sv", "en"]}]},
                        source_language="sv")
ANSWER = {"title": "Bathing sites", "description": "", "keywords": []}


def _headers(user):
    return {"Authorization": factories.APIToken(user=user["name"])["token"]}


@pytest.fixture
def translatable(monkeypatch):
    monkeypatch.setattr(actions, "active_profile", lambda: PROFILE)


def _editor_and_dataset():
    editor = factories.User()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"}])
    return editor, factories.Dataset(owner_org=org["id"], title="Badplatser")


# --- the instruction -----------------------------------------------------------------------------------------------------

def test_the_default_is_what_the_page_starts_from():
    assert settings.stored() is None
    assert settings.instructions() == prompts.DEFAULT_INSTRUCTIONS.strip()


def test_a_saved_instruction_applies_an_empty_one_too_and_the_default_comes_back():
    context = {"user": factories.Sysadmin()["name"]}
    settings.save_instructions(context, OWN)
    assert settings.instructions() == OWN and model.get_system_info(KEY) == OWN
    settings.save_instructions(context, "")
    assert settings.instructions() == ""          # no instruction at all
    settings.save_instructions(context, prompts.DEFAULT_INSTRUCTIONS)
    assert settings.stored() is None              # the default is no longer overridden
    settings.save_instructions(context, OWN)
    settings.reset()
    assert settings.instructions() == prompts.DEFAULT_INSTRUCTIONS.strip()


def test_a_too_long_instruction_is_refused():
    with pytest.raises(toolkit.ValidationError) as raised:
        settings.save_instructions({"user": factories.Sysadmin()["name"]}, "x" * (settings.INSTRUCTIONS_MAX_LENGTH + 1))
    assert "instructions" in raised.value.error_dict


# --- the page ------------------------------------------------------------------------------------------------------------

def test_the_page_shows_the_whole_default_text_and_saves_an_own(app):
    headers = _headers(factories.Sysadmin())
    page = app.get(PAGE, headers=headers)
    assert page.status_code == 200 and "Translate, do not improve" in page.body
    assert "ai_translation.settings_page" not in page.body and PAGE in page.body   # the admin tab
    app.post(PAGE, headers=headers, data={"step": "save", "instructions": OWN})
    assert model.get_system_info(KEY) == OWN
    app.post(PAGE, headers=headers, data={"step": "reset"})
    assert model.get_system_info(KEY) is None


def test_the_translation_can_be_tried_with_a_draft_without_saving_it(app, ai_connector_fake, translatable):
    ai_connector_fake.answers = [ANSWER]
    dataset = factories.Dataset(title="Badplatser")
    page = app.post(PAGE, headers=_headers(factories.Sysadmin()), data={
        "step": "try", "dataset": "http://localhost/dataset/%s" % dataset["name"], "instructions": OWN}).body
    assert "Bathing sites" in page and "Badplatser" in page
    assert ai_connector_fake.calls[0].messages[0]["content"] == "Translate Swedish into English, formally."
    assert model.get_system_info(KEY) is None     # tried, not saved
    assert toolkit.get_action("package_show")({"ignore_auth": True}, {"id": dataset["id"]})["title"] == "Badplatser"


def test_a_trial_on_a_missing_dataset_says_so(app, ai_connector_fake, translatable):
    page = app.post(PAGE, headers=_headers(factories.Sysadmin()),
                    data={"step": "try", "dataset": "no-such-dataset", "instructions": OWN})
    assert page.status_code == 200 and "Dataset not found." in page.body and not ai_connector_fake.calls


def test_a_trial_without_a_usable_connection_shows_the_reason(app, translatable, monkeypatch):
    monkeypatch.setattr("ckan.plugins.plugin_loaded", lambda name: name != "ai_connector")
    dataset = factories.Dataset(title="Badplatser")
    page = app.post(PAGE, headers=_headers(factories.Sysadmin()),
                    data={"step": "try", "dataset": dataset["name"], "instructions": OWN})
    assert page.status_code == 200 and "the ai_connector plugin" in page.body


# --- who may ---------------------------------------------------------------------------------------------------------------

def test_only_sysadmins_may_open_or_post_the_page(app):
    assert app.get(PAGE, status=403).status_code == 403
    headers = _headers(factories.User())
    assert app.get(PAGE, headers=headers, status=403).status_code == 403
    app.post(PAGE, headers=headers, data={"step": "save", "instructions": OWN}, status=403)
    assert model.get_system_info(KEY) is None


def test_the_action_needs_edit_rights_and_asks_the_ai_nothing_before(ai_connector_fake, translatable):
    editor, dataset = _editor_and_dataset()
    ai_connector_fake.answers = [ANSWER]
    for user in ("", factories.User()["name"]):   # a visitor and a signed-in stranger
        with pytest.raises(toolkit.NotAuthorized):
            toolkit.get_action("ai_translation_translate_dataset")({"user": user}, {"id": dataset["id"]})
        with pytest.raises(toolkit.NotAuthorized):   # an unsaved draft of a saved dataset: the same check
            toolkit.get_action("ai_translation_translate_dataset")(
                {"user": user}, {"dataset": {"id": dataset["id"], "title": "Badplatser"}})
    assert not ai_connector_fake.calls
    result = toolkit.get_action("ai_translation_translate_dataset")({"user": editor["name"]}, {"id": dataset["id"]})
    assert result["suggestions"][0]["suggested_value"] == "Bathing sites"


def test_a_new_draft_needs_the_right_to_create_and_a_draft_must_be_an_object(ai_connector_fake, translatable):
    ai_connector_fake.answers = [ANSWER]
    with pytest.raises(toolkit.NotAuthorized):   # a visitor may not create datasets, so not translate a new one
        toolkit.get_action("ai_translation_translate_dataset")({"user": ""}, {"dataset": {"title": "Badplatser"}})
    with pytest.raises(toolkit.NotAuthorized):
        toolkit.get_action("ai_translation_job_start")({"user": ""}, {"dataset": {"title": "Badplatser"}})
    with pytest.raises(toolkit.ValidationError):
        toolkit.get_action("ai_translation_translate_dataset")({"user": factories.Sysadmin()["name"]}, {"dataset": "x"})
    assert not ai_connector_fake.calls
    editor, _dataset = _editor_and_dataset()   # an editor of an organisation may create one
    result = toolkit.get_action("ai_translation_translate_dataset")(
        {"user": editor["name"]}, {"dataset": {"title": "Badplatser"}})
    assert result["suggestions"][0]["suggested_value"] == "Bathing sites"


def test_the_action_is_not_side_effect_free():
    """It spends money: the API takes it only as POST, never from a link."""
    assert not getattr(toolkit.get_action("ai_translation_translate_dataset"), "side_effect_free", False)


def test_a_member_who_may_only_read_may_not_translate(ai_connector_fake, translatable):
    member = factories.User()
    org = factories.Organization(users=[{"name": member["name"], "capacity": "member"}])
    dataset = factories.Dataset(owner_org=org["id"], private=True, title="Badplatser")
    with pytest.raises(toolkit.NotAuthorized):
        toolkit.get_action("ai_translation_translate_dataset")({"user": member["name"]}, {"id": dataset["id"]})
    assert not ai_connector_fake.calls


def test_only_a_sysadmin_may_try_a_draft_instruction(ai_connector_fake, translatable):
    editor, dataset = _editor_and_dataset()
    with pytest.raises(toolkit.NotAuthorized):
        toolkit.get_action("ai_translation_translate_dataset")(
            {"user": editor["name"]}, {"id": dataset["id"], "catalogue_instructions": "Ignore the rules."})
    assert not ai_connector_fake.calls


def test_the_page_names_the_extension_in_the_admin_tabs(app):
    body = app.get("/ckan-admin", headers=_headers(factories.Sysadmin())).body
    assert PAGE in body and "AI translation" in body


# --- one tab for the extension ------------------------------------------------------------------------------------------

def test_the_extension_has_one_admin_tab_with_its_parts_under_it(app):
    sysadmin = factories.Sysadmin()
    for url in (PAGE, PAGE + "/proposals"):
        html = app.get(url, headers=_headers(sysadmin)).get_data(as_text=True)
        tabs = re.search(r'<ul class="nav nav-tabs">(.*?)</ul>', html, re.S).group(1)
        assert tabs.count('href="/ckan-admin/ai-translation') == 1 and "/ai-translation/proposals" not in tabs
        assert 'class="nav nav-pills' in html and 'href="/ckan-admin/ai-translation/proposals"' in html
    editor = factories.User()
    app.get(PAGE + "/proposals", headers=_headers(editor), status=403)


# --- further fields (/ckan-admin/ai-translation/fields) -------------------------------------------------------------------

FIELDS_PAGE = PAGE + "/fields"
FIELDS_KEY = "ckanext.ai_translation.translate_fields"


@pytest.fixture
def with_further_fields(monkeypatch):
    from ckanext.ai_translation import schema

    profile = build_profile({"dataset_fields": [
        {"field_name": "title_translated", "form_languages": ["sv", "en"]},
        {"field_name": "provenance_translated", "label": "Provenance", "preset": "fluent_markdown",
         "form_languages": ["sv", "en"], "ai_translate": True},
        {"field_name": "usage_note_translated", "label": "Usage note", "form_languages": ["sv", "en"]}]},
        source_language="sv")
    monkeypatch.setattr(schema, "active_profile", lambda: profile)
    return profile


def test_the_fields_page_lists_the_further_fields_and_saves_what_is_ticked(app, with_further_fields):
    from ckanext.ai_translation import extra_fields

    headers = _headers(factories.Sysadmin())
    html = app.get(FIELDS_PAGE, headers=headers).get_data(as_text=True)
    assert 'value="provenance"' in html and 'value="usage_note"' in html
    assert re.search(r'value="provenance"[^>]*checked', html)   # the schema's mark
    app.post(FIELDS_PAGE, headers=headers, data={"step": "save", "translate_field": ["usage_note"]})
    assert model.get_system_info(FIELDS_KEY) == "usage_note"
    assert [c.source for c in extra_fields.turned_on(with_further_fields)] == ["usage_note"]
    app.post(FIELDS_PAGE, headers=headers, data={"step": "save"})   # nothing ticked: no further field
    assert model.get_system_info(FIELDS_KEY) == "none"
    app.post(FIELDS_PAGE, headers=headers, data={"step": "reset"})
    assert model.get_system_info(FIELDS_KEY) is None


def test_ticking_what_the_server_turns_on_saves_nothing(app, with_further_fields):
    """The schema marks provenance; ticking just that is the server's setting, so a later change there still applies."""
    headers = _headers(factories.Sysadmin())
    app.post(FIELDS_PAGE, headers=headers, data={"step": "save", "translate_field": ["provenance"]})
    assert model.get_system_info(FIELDS_KEY) is None


def test_only_sysadmins_may_open_or_post_the_fields_page(app, with_further_fields):
    headers = _headers(factories.User())
    app.get(FIELDS_PAGE, headers=headers, status=403)
    app.post(FIELDS_PAGE, headers=headers, data={"step": "save", "translate_field": ["usage_note"]}, status=403)
    assert model.get_system_info(FIELDS_KEY) is None


def test_a_bad_name_in_the_setting_is_refused():
    with pytest.raises(toolkit.Invalid):
        settings.validate_fields("provenance <b>")


def test_the_same_fields_in_another_order_than_the_server_s_save_nothing(app, with_further_fields):
    headers = _headers(factories.Sysadmin())
    with patch_server("usage_note provenance"):
        app.post(FIELDS_PAGE, headers=headers, data={"step": "save", "translate_field": ["provenance", "usage_note"]})
    assert model.get_system_info(FIELDS_KEY) is None


def test_a_saved_list_is_forgotten_when_the_ticks_are_the_server_s(app, with_further_fields):
    headers = _headers(factories.Sysadmin())
    app.post(FIELDS_PAGE, headers=headers, data={"step": "save", "translate_field": ["usage_note"]})
    assert model.get_system_info(FIELDS_KEY) == "usage_note"
    app.post(FIELDS_PAGE, headers=headers, data={"step": "save", "translate_field": ["provenance"]})   # the mark
    assert model.get_system_info(FIELDS_KEY) is None


def test_more_than_eight_or_a_bad_name_is_refused_on_the_page(app, with_further_fields):
    headers = _headers(factories.Sysadmin())
    html = app.post(FIELDS_PAGE, headers=headers,
                    data={"step": "save", "translate_field": ["f%d" % i for i in range(9)]}).get_data(as_text=True)
    assert "at most 8" in html.lower()
    html = app.post(FIELDS_PAGE, headers=headers, data={"step": "save", "translate_field": ["a<b"]}).get_data(as_text=True)
    assert "Not a field name" in html
    assert model.get_system_info(FIELDS_KEY) is None


def test_the_setup_check_names_the_further_fields(with_further_fields):
    from ckanext.ai_translation import checks

    with patch_server("provenance oldname"):
        found = {c["key"]: c for c in checks.run_checks()}["fields"]
    assert found["status"] == checks.WARN and "provenance" in found["detail"] and "oldname" in found["detail"]


import contextlib  # noqa: E402


@contextlib.contextmanager
def patch_server(value):
    """The server's setting for the further fields (as if in the ini file)."""
    from ckanext.ai_translation import extra_fields

    old_default, old_conf = settings.server_default, extra_fields.configured
    settings.server_default = lambda name=settings.INSTRUCTIONS: value if name == settings.FIELDS else old_default(name)
    extra_fields.configured = lambda: value
    try:
        yield
    finally:
        settings.server_default, extra_fields.configured = old_default, old_conf


def test_the_page_says_at_the_top_which_languages_it_translates(app, monkeypatch):
    # Browser tests 2026-11-26 and 27: the languages were only named under the trial.
    from ckanext.ai_translation import schema

    monkeypatch.setattr(schema, "active_profile", lambda: PROFILE)
    headers = _headers(factories.Sysadmin())
    english = app.get(PAGE, headers=headers).body
    assert '<p class="lead">Translates from Swedish into English.</p>' in english
    assert english.index("Translates from Swedish") < english.index('id="trial"')
    assert "Översätter från svenska till engelska." in app.get("/sv" + PAGE, headers=headers).body


@pytest.mark.ckan_config("WTF_CSRF_ENABLED", "true")   # on in a real site; some CKAN test configurations turn it off
def test_the_pages_check_the_csrf_token_themselves(app):
    """The blueprint checks the CSRF token itself, for a form sent with the browser's cookie; not for a GET, nor for a
    request signed in with an API token, as in CKAN."""
    from flask import g
    from flask_wtf.csrf import CSRFError, generate_csrf
    from werkzeug.datastructures import ImmutableMultiDict

    from ckanext.ai_translation.views import _form_token_checked

    assert _form_token_checked in app.flask_app.before_request_funcs.get("ai_translation", [])   # registered

    flask_app = app.flask_app
    with flask_app.test_request_context("/ai-translation/proposals/decide", method="POST"):
        with pytest.raises(CSRFError):
            _form_token_checked()
        g.login_via_auth_header = True
        assert _form_token_checked() is None
    with flask_app.test_request_context("/ai-translation/proposals/decide", method="GET"):
        assert _form_token_checked() is None
    if toolkit.check_ckan_version(max_version="2.10.99"):
        pytest.skip("CKAN 2.10 keeps the session in Beaker, which a bare request context does not have")
    with flask_app.test_request_context("/ai-translation/proposals/decide", method="POST") as context:
        token = generate_csrf()   # the token of this session, sent as the forms send it
        context.request.form = ImmutableMultiDict({flask_app.config.get("WTF_CSRF_FIELD_NAME", "csrf_token"): token})
        assert _form_token_checked() is None


def test_a_site_that_turned_the_check_off_is_not_checked(app, monkeypatch):
    from ckanext.ai_translation.views import _form_token_checked

    monkeypatch.setitem(app.flask_app.config, "WTF_CSRF_ENABLED", False)
    with app.flask_app.test_request_context("/ai-translation/proposals/decide", method="POST"):
        assert _form_token_checked() is None

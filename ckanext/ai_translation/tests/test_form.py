"""The translation part of the dataset form: who sees it, what it shows (findings, an open proposal), the check action
behind it, and the dashboard tab to the proposals. No AI is called; nothing here saves a translation."""

import json

import pytest
from ckan import model as ckan_model
from ckan.plugins import toolkit
from ckan.tests import factories

from ckanext.ai_translation import form, proposals, schema
from ckanext.ai_translation.model import PENDING, TranslationProposal
from ckanext.ai_translation.rules import OUTDATED, source_digest
from ckanext.ai_translation.tests.test_proposals import SUGGESTIONS, ai_translation_db  # noqa: F401 (a fixture)
from ckanext.ai_translation.tests.test_translate import PROFILE

pytestmark = [pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector"),
              pytest.mark.usefixtures("with_plugins")]


@pytest.fixture
def translating(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: PROFILE)
    monkeypatch.setattr(proposals, "active_profile", lambda: PROFILE)


def _org_with(**capacities):
    users = {name: factories.UserWithToken() for name in capacities}
    org = factories.Organization(users=[{"name": users[name]["name"], "capacity": capacity}
                                        for name, capacity in capacities.items()])
    return org, users


# --- pure: a draft's findings ------------------------------------------------------------------------------------------

def test_a_translation_changed_in_the_form_is_not_out_of_date():
    saved = {"title": "Badplatser 2025", "title_translated": {"sv": "Badplatser 2025", "en": "Bathing sites"},
             "translation_hashes": json.dumps({"title_translated:en": source_digest("Badplatser")})}
    as_saved = {"title_translated-sv": "Badplatser 2025", "title_translated-en": "Bathing sites"}
    outdated = form.with_saved_state(as_saved, saved, PROFILE)
    assert json.loads(outdated["translation_hashes"]) == {"title_translated:en": source_digest("Badplatser")}
    edited = form.with_saved_state(dict(as_saved, **{"title_translated-en": "Bathing sites 2025"}), saved, PROFILE)
    assert json.loads(edited["translation_hashes"]) == {"title_translated:en": source_digest("Badplatser 2025")}
    # Without a saved dataset, or with the checksums in the draft, the draft is left as it is.
    assert form.with_saved_state(as_saved, None, PROFILE) is as_saved


@pytest.mark.usefixtures("translating")
def test_the_draft_findings_follow_the_form():
    saved = {"title": "Badplatser 2025", "title_translated": {"sv": "Badplatser 2025", "en": "Bathing sites"},
             "translation_hashes": json.dumps({"title_translated:en": source_digest("Badplatser")})}
    draft = {"title_translated-sv": "Badplatser 2025", "title_translated-en": "Bathing sites"}
    assert [f["code"] for f in form.draft_findings(draft, saved)] == [OUTDATED]
    assert form.draft_findings(dict(draft, **{"title_translated-en": "Bathing sites 2025"}), saved) == []


def test_line_breaks_as_the_browser_posts_them_count_as_the_same_text():
    saved = {"notes": "a\r\nb", "notes_translated": {"sv": "a\r\nb", "en": "c\r\nd"},
             "translation_hashes": json.dumps({"notes_translated:en": source_digest("old")})}
    draft = {"notes_translated-sv": "a\r\nb", "notes_translated-en": "c\r\nd"}   # as the script sends a text area
    assert json.loads(form.with_saved_state(draft, saved, PROFILE)["translation_hashes"]) == {
        "notes_translated:en": source_digest("old")}
    # The first time an imported dataset is opened it is stored with LF: still the same text, and still outdated.
    imported = dict(saved, notes="a\nb", notes_translated={"sv": "a\nb", "en": "c\nd"})
    assert json.loads(form.with_saved_state(draft, imported, PROFILE)["translation_hashes"]) == {
        "notes_translated:en": source_digest("old")}


@pytest.mark.usefixtures("translating")
def test_a_form_drawn_again_after_an_error_is_read_from_the_posted_inputs():
    saved = {"title": "Badplatser", "title_translated": {"sv": "Badplatser", "en": "Bathing sites"},
             "translation_hashes": json.dumps({"title_translated:en": source_digest("Badplatser")})}
    # CKAN draws it from the saved dataset updated with the posted inputs: a new Swedish title, the old English one.
    mixed = dict(saved, **{"title_translated-sv": "Badplatser 2025", "title_translated-en": "Bathing sites"})
    draft = form._as_draft(mixed, saved)
    assert "title" not in draft and "translation_hashes" not in draft
    assert [f["code"] for f in form.draft_findings(draft, saved)] == [OUTDATED]


# --- the check action ----------------------------------------------------------------------------------------------------

@pytest.mark.usefixtures("translating", "clean_db")
def test_the_check_needs_edit_access_and_gives_the_findings():
    org, users = _org_with(editor="editor", member="member")
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
    draft = {"id": dataset["id"], "title": "Badplatser"}
    result = toolkit.get_action("ai_translation_check")({"user": users["editor"]["name"]}, {"dataset": draft})
    assert [(f["field"], f["severity"]) for f in result["findings"]] == [("title_translated", "info")]
    with pytest.raises(toolkit.NotAuthorized):
        toolkit.get_action("ai_translation_check")({"user": users["member"]["name"], "ignore_auth": False},
                                                   {"dataset": draft})
    with pytest.raises(toolkit.NotAuthorized):
        toolkit.get_action("ai_translation_check")({"user": "", "ignore_auth": False}, {"dataset": {"title": "x"}})


@pytest.mark.usefixtures("translating", "clean_db")
def test_the_check_reads_the_saved_checksums_for_a_draft_and_takes_a_saved_dataset_by_id(monkeypatch):
    org, users = _org_with(editor="editor")
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
    saved = dict(toolkit.get_action("package_show")({"ignore_auth": True}, {"id": dataset["id"]}),
                 title_translated={"sv": "Badplatser", "en": "Bathing sites"},
                 translation_hashes=json.dumps({"title_translated:en": source_digest("Old title")}))
    real = toolkit.get_action

    def get_action(name):
        return (lambda context, data: saved) if name == "package_show" else real(name)
    monkeypatch.setattr(form.toolkit, "get_action", get_action)
    context = {"user": users["editor"]["name"]}
    draft = {"id": dataset["id"], "title_translated-sv": "Badplatser", "title_translated-en": "Bathing sites"}
    assert [f["code"] for f in toolkit.get_action("ai_translation_check")(dict(context), {"dataset": draft})["findings"]] \
        == [OUTDATED]
    # The translation changed in the form: it will be counted as made from the current text.
    draft["title_translated-en"] = "Bathing places"
    assert toolkit.get_action("ai_translation_check")(dict(context), {"dataset": draft})["findings"] == []


@pytest.mark.usefixtures("translating", "clean_db")
def test_the_check_of_a_saved_dataset_by_id():
    org, users = _org_with(editor="editor")
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
    result = toolkit.get_action("ai_translation_check")({"user": users["editor"]["name"]}, {"id": dataset["id"]})
    assert {f["code"] for f in result["findings"]} == {"translation_missing"}


@pytest.mark.usefixtures("translating", "clean_db", "with_request_context")
def test_without_the_proposals_table_the_form_shows_no_proposal_and_the_request_goes_on(migrate_db_for):
    migrate_db_for("ai_translation", "base", forward=False)
    try:
        org, users = _org_with(editor="editor")
        dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
        assert form.pending_proposal(dataset["id"], users["editor"]["name"]) is None
        # The failed query was rolled back: the session still works.
        assert ckan_model.Session.query(ckan_model.Package).filter_by(id=dataset["id"]).count() == 1
    finally:
        migrate_db_for("ai_translation")


# --- the edit page -------------------------------------------------------------------------------------------------------

@pytest.mark.usefixtures("translating", "clean_db")
def test_an_editor_sees_the_section_with_the_findings(app):
    org, users = _org_with(editor="editor")
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
    html = app.get("/dataset/edit/%s" % dataset["name"],
                   headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "data-ai-translation-form" in html
    assert 'data-dataset-id="%s"' % dataset["id"] in html
    assert 'data-code="translation_missing"' in html
    assert "Get translations" in html
    assert "/ai-translation/proposals" in html
    assert "data-ai-translation-proposal " not in html   # no proposal yet
    assert "translation-form.js" in html or "_form.js" in html


@pytest.mark.usefixtures("translating", "clean_db")
def test_the_section_is_in_the_page_language(app):
    org, users = _org_with(editor="editor")
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
    html = app.get("/sv/dataset/edit/%s" % dataset["name"],
                   headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "Hämta översättningar" in html
    # The suggestions' names come from the page (data-labels), not from the job, which runs without the page's language.
    import html as markup
    import re
    labels = json.loads(markup.unescape(re.search(r'data-labels="([^"]*)"', html).group(1)))
    assert labels["languages"]["en"] == "engelska"
    assert "title" in labels["fields"] and "notes" in labels["fields"]


@pytest.mark.usefixtures("clean_db")
def test_the_suggestions_names_follow_the_page_language(app, monkeypatch):
    # A label per language in the schema: the page's language picks it (browser test 2026-11-26: "Title (English)").
    from ckanext.ai_translation.tests.test_translate import SCHEMA
    fields = [dict(f, label={"en": "Title", "sv": "Titel"}) if f["field_name"] == "title_translated" else f
              for f in SCHEMA["dataset_fields"]]
    profile = schema.build_profile(dict(SCHEMA, dataset_fields=fields))
    monkeypatch.setattr(schema, "active_profile", lambda: profile)
    monkeypatch.setattr(proposals, "active_profile", lambda: profile)
    org, users = _org_with(editor="editor")
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
    import html as markup
    import re

    def labels(prefix):
        page = app.get("%s/dataset/edit/%s" % (prefix, dataset["name"]),
                       headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
        return json.loads(markup.unescape(re.search(r'data-labels="([^"]*)"', page).group(1)))

    swedish, english = labels("/sv"), labels("")
    assert (swedish["fields"]["title"], swedish["languages"]["sv"]) == ("Titel", "svenska")
    assert (english["fields"]["title"], english["languages"]["sv"]) == ("Title", "Swedish")


@pytest.mark.usefixtures("translating", "clean_db")
def test_the_new_dataset_form_has_the_section_for_someone_who_may_create(app):
    org, users = _org_with(editor="editor")
    html = app.get("/dataset/new", headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "data-ai-translation-form" in html
    assert 'data-dataset-id=""' in html


@pytest.mark.usefixtures("clean_db")
def test_no_section_when_the_schema_translates_nothing(app, monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: schema.TranslationProfile())
    org, users = _org_with(editor="editor")
    dataset = factories.Dataset(owner_org=org["id"])
    html = app.get("/dataset/edit/%s" % dataset["name"],
                   headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "data-ai-translation-form" not in html


@pytest.mark.usefixtures("translating", "clean_db")
def test_someone_who_may_not_edit_gets_no_section(app):
    org, users = _org_with(editor="editor", member="member")
    dataset = factories.Dataset(owner_org=org["id"])
    outsider = factories.User()
    with app.flask_app.test_request_context():
        assert form.may_edit(dataset["id"], users["editor"]["name"]) is True
        assert form.may_edit(dataset["id"], users["member"]["name"]) is False
        assert form.may_edit(dataset["id"], outsider["name"]) is False
        assert form.may_edit(dataset["id"], "") is False
    # The edit page itself is refused to them, and so the section with it.
    response = app.get("/dataset/edit/%s" % dataset["name"], headers={"Authorization": users["member"]["token"]},
                       status=403)
    assert "data-ai-translation-form" not in response.get_data(as_text=True)


@pytest.mark.usefixtures("translating", "clean_db", "with_request_context")
def test_the_section_helper_shows_nothing_to_a_reader(monkeypatch):
    org, users = _org_with(member="member")
    dataset = factories.Dataset(owner_org=org["id"])
    monkeypatch.setattr(form, "_user", lambda: users["member"]["name"])
    assert form.form_section(dataset) is None


@pytest.mark.usefixtures("with_plugins", "translating", "ai_translation_db")
def test_an_open_proposal_is_shown_in_the_form(app):
    org, users = _org_with(editor="editor")
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser", tags=[{"name": "badplats"}, {"name": "vatten"}])
    shown = toolkit.get_action("package_show")({"ignore_auth": True}, {"id": dataset["id"]})
    item = TranslationProposal(package_id=dataset["id"], status=PENDING, source_digest=proposals.digest_of(shown, PROFILE),
                               suggestions=json.dumps(SUGGESTIONS))
    ckan_model.Session.add(item)
    ckan_model.Session.commit()
    item_id = item.id
    html = app.get("/dataset/edit/%s" % dataset["name"],
                   headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "data-ai-translation-proposal " in html or "data-ai-translation-proposal\n" in html
    assert "Bathing sites" in html   # in the proposal's JSON

    # One made from another source text is not shown: it would translate text that is no longer there.
    ckan_model.Session.query(TranslationProposal).filter_by(id=item_id).update({"source_digest": "other"})
    ckan_model.Session.commit()
    html = app.get("/dataset/edit/%s" % dataset["name"],
                   headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "Bathing sites" not in html


# --- the dashboard tab ---------------------------------------------------------------------------------------------------

@pytest.mark.usefixtures("translating", "clean_db")
def test_the_dashboard_links_editors_to_the_proposals(app):
    org, users = _org_with(editor="editor", member="member")
    html = app.get("/dashboard/datasets", headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "/ai-translation/proposals" in html and "AI translation" in html   # one tab, named after the extension
    html = app.get("/dashboard/datasets", headers={"Authorization": users["member"]["token"]}).get_data(as_text=True)
    assert "/ai-translation/proposals" not in html


@pytest.mark.usefixtures("clean_db")
def test_no_dashboard_tab_when_the_schema_translates_nothing(app, monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: schema.TranslationProfile())
    org, users = _org_with(editor="editor")
    html = app.get("/dashboard/datasets", headers={"Authorization": users["editor"]["token"]}).get_data(as_text=True)
    assert "/ai-translation/proposals" not in html

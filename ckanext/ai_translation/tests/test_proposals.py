"""Translation proposals for the whole catalogue: the table and its migration, storage, what is proposed, applying and
rejecting, who sees what, the page, the command and the setup check. The AI call and (where noted) the dataset actions are
replaced by fakes; nothing here calls an AI service."""

import json

import pytest
from ckan import model as ckan_model
from ckan.plugins import toolkit
from ckan.tests import factories
from click.testing import CliRunner

from ckanext.ai_translation import checks, cli, proposals
from ckanext.ai_translation.model import APPLIED, PENDING, REJECTED, STALE, TranslationProposal
from ckanext.ai_translation.schema import build_profile
from ckanext.ai_translation.tests.test_translate import SCHEMA

PROFILE = build_profile(SCHEMA)

SUGGESTIONS = [
    {"field": "title", "target_field": "title_translated", "language": "en", "language_label": "English",
     "source_language": "sv", "source_language_label": "Swedish", "label": "Title", "suggested_value": "Bathing sites",
     "source_value": "Badplatser", "machine_translated": True},
    {"field": "tag_string", "target_field": "keywords_translated", "language": "en", "language_label": "English",
     "source_language": "sv", "source_language_label": "Swedish", "label": "Keywords",
     "suggested_value": ["bathing site", "water"], "source_value": ["badplats", "vatten"], "machine_translated": True},
]


def _dataset(title="Badplatser", english="", keywords=("badplats", "vatten"), **extra):
    data = {"id": "d-1", "name": "badplatser", "title": title,
            "title_translated": {"sv": title, **({"en": english} if english else {})},
            "notes": "Text.", "notes_translated": {"sv": "Text."},
            "tags": [{"name": k} for k in keywords], "keywords_translated": {"sv": list(keywords)}}
    data.update(extra)
    return data


# --- Pure functions ----------------------------------------------------------------------------------------------------

def test_a_proposal_stored_before_the_line_breaks_were_made_equal_still_counts():
    """Up to 0.2.1 the digest was of the text with its CRLF: a rejected proposal must not be asked for again."""
    import hashlib
    from types import SimpleNamespace

    crlf = _dataset(title="Bad\r\nplatser")
    texts = proposals.source_texts(crlf, PROFILE)
    old = {field: hashlib.sha256(str(value or "").strip().encode()).hexdigest()[:16] if not isinstance(value, (list, tuple))
           else proposals.source_digest(value) for field, value in sorted(texts.items())}
    item = SimpleNamespace(source_digest=hashlib.sha256(json.dumps(old).encode()).hexdigest())
    assert item.source_digest != proposals.digest_of(crlf, PROFILE)
    assert proposals.same_source(item, crlf, PROFILE)
    assert proposals.same_source(item, _dataset(title="Bad\nplatser"), PROFILE)   # stored with LF since, by an import
    assert not proposals.same_source(item, _dataset(title="Bad\r\nplatser 2025"), PROFILE)
    now = SimpleNamespace(source_digest=proposals.digest_of(crlf, PROFILE))
    assert proposals.same_source(now, _dataset(title="Bad\nplatser"), PROFILE)


def test_the_digest_follows_the_source_text_and_not_the_translation():
    base = proposals.digest_of(_dataset(), PROFILE)
    assert proposals.digest_of(_dataset(english="Bathing sites"), PROFILE) == base
    assert proposals.digest_of(_dataset(title="Badplatser 2025"), PROFILE) != base
    assert proposals.digest_of(_dataset(keywords=("badplats",)), PROFILE) != base


def test_a_missing_translation_is_proposed_and_an_existing_one_is_not():
    assert proposals.needs_translation(_dataset(), PROFILE)
    complete = _dataset(english="Bathing sites", notes_translated={"sv": "Text.", "en": "Text."},
                        keywords_translated={"sv": ["badplats", "vatten"], "en": ["bathing site"]})
    assert not proposals.needs_translation(complete, PROFILE)


def test_applying_adds_the_language_and_keeps_the_others():
    patch = proposals.build_patch(_dataset(), SUGGESTIONS)
    assert patch["title_translated"] == {"sv": "Badplatser", "en": "Bathing sites"}
    assert patch["keywords_translated"] == {"sv": ["badplats", "vatten"], "en": ["bathing site", "water"]}


def test_a_field_stored_as_json_text_keeps_its_other_languages():
    """A review 2026-12-13: a multilingual field given as JSON text lost every language but the one applied."""
    dataset = _dataset(title_translated=json.dumps({"sv": "Badplatser", "fi": "Uimapaikat"}))
    patch = proposals.build_patch(dataset, SUGGESTIONS[:1])
    assert patch["title_translated"] == {"sv": "Badplatser", "fi": "Uimapaikat", "en": "Bathing sites"}


def test_keywords_are_added_to_the_existing_ones_without_repeats():
    dataset = _dataset(keywords_translated={"sv": ["badplats"], "en": ["Water", "lake"]})
    patch = proposals.build_patch(dataset, SUGGESTIONS)
    assert patch["keywords_translated"]["en"] == ["Water", "lake", "bathing site"]


def test_the_editors_text_replaces_the_suggestion_and_other_form_keys_are_ignored():
    key = proposals.edit_key(SUGGESTIONS[0])
    patch = proposals.build_patch(_dataset(), SUGGESTIONS, {key: " Bathing places ", "private": "False",
                                                            "owner_org": "elsewhere"})
    assert patch["title_translated"]["en"] == "Bathing places"
    assert set(patch) == {"title_translated", "keywords_translated"}


# --- With a database ---------------------------------------------------------------------------------------------------

integration = [
    pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector"),
    pytest.mark.usefixtures("with_plugins", "ai_translation_db"),
]


def _mark(test):
    for mark in reversed(integration):
        test = mark(test)
    return test


@pytest.fixture
def ai_translation_db(clean_db, migrate_db_for):
    migrate_db_for("ai_translation")


@pytest.fixture(autouse=True)
def fake_profile(monkeypatch):
    monkeypatch.setattr(proposals, "active_profile", lambda: PROFILE)


class FakeCkan:
    """Replaces ``toolkit.get_action`` and ``check_access`` inside proposals.py, and the AI call."""

    def __init__(self, monkeypatch, dataset=None, allowed=True):
        self.dataset, self.patches, self.contexts, self.translated = dataset or _dataset(), [], [], 0
        self.allowed, self.searches = allowed, []

        def get_action(name):
            def call(context, data):
                if name == "package_show":
                    return self.dataset
                if name == "package_patch":
                    self.patches.append(data)
                    self.contexts.append(dict(context))
                    return data
                if name == "package_search":
                    self.searches.append(dict(data))
                    return {"results": [self.dataset], "count": 1}
                if name == "get_site_user":
                    return {"name": "site"}
                raise AssertionError(name)
            return call

        def check_access(name, context, data):
            if not self.allowed:
                raise toolkit.NotAuthorized()

        monkeypatch.setattr(proposals.toolkit, "get_action", get_action)
        monkeypatch.setattr(proposals.toolkit, "check_access", check_access)
        monkeypatch.setattr(proposals, "_translate", self._translate)

    def _translate(self, context, dataset_id, missing_only=True):
        self.translated += 1
        return {"suggestions": [dict(s) for s in SUGGESTIONS], "failed": []}


def _all():
    return ckan_model.Session.query(TranslationProposal).order_by(TranslationProposal.created).all()


def _has_table():
    from sqlalchemy import inspect

    return inspect(ckan_model.meta.engine).has_table("ai_translation_proposal")


@pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector")
@pytest.mark.usefixtures("with_plugins", "clean_db")
def test_the_migration_creates_the_table_and_takes_it_away_again(migrate_db_for):
    migrate_db_for("ai_translation")
    assert _has_table()
    indexes = {index["name"] for index in __import__("sqlalchemy").inspect(ckan_model.meta.engine).get_indexes(
        "ai_translation_proposal")}
    assert {"idx_ai_translation_proposal_package", "idx_ai_translation_proposal_status"} <= indexes
    migrate_db_for("ai_translation", "base", forward=False)
    assert not _has_table()
    migrate_db_for("ai_translation")   # the next test finds it as it expects
    assert _has_table()


@_mark
def test_a_proposal_is_stored_and_a_new_one_replaces_the_open_one(monkeypatch):
    fake = FakeCkan(monkeypatch)
    first = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    second = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    assert first.status == STALE and second.status == PENDING
    assert [item.status for item in _all()] == [STALE, PENDING]
    assert json.loads(second.suggestions)[0]["suggested_value"] == "Bathing sites"
    assert fake.patches == []


@_mark
def test_a_suggestion_equal_to_its_source_is_dropped(monkeypatch):
    fake = FakeCkan(monkeypatch)
    same = [dict(SUGGESTIONS[0], source_value="Badplatser", suggested_value=" badplatser "),
            dict(SUGGESTIONS[1], source_value=["Bad", "vatten"], suggested_value=["vatten", "bad"])]
    monkeypatch.setattr(proposals, "_translate", lambda context, dataset_id, missing_only=True: {"suggestions": same})
    assert proposals.propose({"user": "site"}, fake.dataset, PROFILE) is None
    assert _all() == []
    mixed = same + [dict(SUGGESTIONS[0], language="de", suggested_value="Badestellen")]
    monkeypatch.setattr(proposals, "_translate", lambda context, dataset_id, missing_only=True: {"suggestions": mixed})
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    assert [s["language"] for s in json.loads(item.suggestions)] == ["de"]


@_mark
def test_nothing_is_stored_when_the_ai_has_nothing_to_suggest(monkeypatch):
    fake = FakeCkan(monkeypatch)
    monkeypatch.setattr(proposals, "_translate", lambda context, dataset_id, missing_only=True: {"suggestions": []})
    assert proposals.propose({"user": "site"}, fake.dataset, PROFILE) is None
    assert _all() == []


@_mark
def test_every_page_of_the_search_is_read_when_the_portal_gives_fewer_rows_than_asked(monkeypatch):
    # Review 2026-12-13: with ckan.search.rows_max below the page size, the list ended after the first page.
    FakeCkan(monkeypatch)
    datasets = [_dataset(id="d-%d" % n, name="d%d" % n) for n in range(5)]

    def search(context, data):
        return {"results": datasets[data["start"]:data["start"] + 2], "count": len(datasets)}
    monkeypatch.setattr(proposals.toolkit, "get_action", lambda name: search)
    assert [d["id"] for d in proposals.candidates({"user": "site"}, PROFILE)] == ["d-%d" % n for n in range(5)]


@_mark
def test_a_dataset_with_a_proposal_or_a_decision_for_the_same_text_is_not_asked_again(monkeypatch):
    fake = FakeCkan(monkeypatch)
    assert [d["id"] for d in proposals.candidates({"user": "site"}, PROFILE)] == ["d-1"]
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    assert list(proposals.candidates({"user": "site"}, PROFILE)) == []
    proposals.reject("site", item.id)
    assert list(proposals.candidates({"user": "site"}, PROFILE)) == []
    # The source text changes: it is a candidate again.
    fake.dataset = _dataset(title="Badplatser 2025")
    assert [d["id"] for d in proposals.candidates({"user": "site"}, PROFILE)] == ["d-1"]


@_mark
def test_applying_saves_through_the_dataset_actions_as_the_editor(monkeypatch):
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    proposals.apply("editor", item.id, {proposals.edit_key(SUGGESTIONS[0]): "Bathing places",
                                        proposals.edit_key(SUGGESTIONS[1]): "bathing site, water"})
    [patch] = fake.patches
    assert patch["id"] == "d-1" and patch["title_translated"]["en"] == "Bathing places"
    assert patch["keywords_translated"]["en"] == ["bathing site", "water"]
    # As the editor, with the editor's permissions: no ignore_auth, no site user.
    assert fake.contexts == [{"user": "editor"}]
    done = _all()[0]
    assert (done.status, done.decided_by) == (APPLIED, "editor")
    with pytest.raises(proposals.ProposalError):
        proposals.apply("editor", item.id)


@_mark
def test_applying_from_the_page_applies_only_what_the_page_showed(monkeypatch):
    # Review 2026-12-13: the page left out the title, since a colleague had written one; the colleague empties it again
    # before the editor applies. The AI title, which nobody read, is not saved.
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    proposals.apply("editor", item.id, {proposals.edit_key(SUGGESTIONS[1]): "bathing site, water"})
    [patch] = fake.patches
    assert "title_translated" not in patch
    assert patch["keywords_translated"]["en"] == ["bathing site", "water"]


@_mark
def test_a_proposal_none_of_whose_shown_suggestions_is_open_is_not_applied(monkeypatch):
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    with pytest.raises(proposals.ProposalError, match="changed"):
        proposals.apply("editor", item.id, {"notes_translated__en": "Not in this proposal"})
    assert fake.patches == []


@_mark
def test_a_proposal_for_changed_source_text_is_refused_and_marked_stale(monkeypatch):
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    fake.dataset = _dataset(title="Badplatser 2025")
    with pytest.raises(proposals.ProposalError, match="changed"):
        proposals.apply("editor", item.id)
    assert fake.patches == [] and _all()[0].status == STALE


@_mark
def test_someone_who_may_not_edit_the_dataset_cannot_apply_or_reject(monkeypatch):
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    fake.allowed = False
    for action in (proposals.apply, proposals.reject):
        with pytest.raises(proposals.ProposalError, match="may not edit"):
            action("outsider", item.id)
        with pytest.raises(proposals.ProposalError, match="may not edit"):
            action("", item.id)
    assert fake.patches == [] and _all()[0].status == PENDING


@_mark
def test_a_rejected_proposal_changes_nothing(monkeypatch):
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    proposals.reject("editor", item.id)
    assert _all()[0].status == REJECTED and fake.patches == []


def _stored(package_id, digest=None):
    """A proposal made from the dataset's text as it is now (``digest`` None), or from another text."""
    if digest is None:
        from ckanext.ai_translation.schema import active_profile

        dataset = toolkit.get_action("package_show")({"ignore_auth": True}, {"id": package_id})
        digest = proposals.digest_of(dataset, active_profile())
    item = TranslationProposal(package_id=package_id, status=PENDING, source_digest=digest,
                               suggestions=json.dumps(SUGGESTIONS))
    ckan_model.Session.add(item)
    ckan_model.Session.commit()
    return item


@_mark
def test_with_the_real_permissions_an_outsider_is_refused_and_an_editor_writes_as_themselves(monkeypatch):
    """CKAN's own access check, with real users: only package_patch is recorded instead of run (the test portal has no
    multilingual fields to save into)."""
    editor, outsider = factories.User(), factories.User()
    member = factories.User()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"},
                                        {"name": member["name"], "capacity": "member"}])
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser")
    shown = toolkit.get_action("package_show")({"ignore_auth": True}, {"id": dataset["id"]})
    item = _stored(dataset["id"], proposals.digest_of(shown, PROFILE))
    real, patched = toolkit.get_action, []

    def get_action(name):
        if name == "package_patch":
            return lambda context, data: patched.append((dict(context), data))
        return real(name)

    monkeypatch.setattr(proposals.toolkit, "get_action", get_action)
    for user in (outsider["name"], member["name"]):
        for action in (proposals.apply, proposals.reject):
            with pytest.raises(proposals.ProposalError, match="may not edit"):
                action(user, item.id)
    assert patched == [] and _all()[0].status == PENDING
    proposals.apply(editor["name"], item.id)
    [(context, data)] = patched
    assert context == {"user": editor["name"]} and data["id"] == dataset["id"]
    assert _all()[0].decided_by == editor["name"]


@_mark
def test_who_sees_which_proposals():
    editor, member, outsider, sysadmin = factories.User(), factories.User(), factories.User(), factories.Sysadmin()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"},
                                        {"name": member["name"], "capacity": "member"}])
    other = factories.Organization()
    mine = factories.Dataset(owner_org=org["id"])
    theirs = factories.Dataset(owner_org=other["id"])
    _stored(mine["id"]), _stored(theirs["id"])
    assert [item.package_id for item in proposals.pending_for(editor["name"])[0]] == [mine["id"]]
    assert proposals.pending_for(member["name"]) == ([], 0)
    assert proposals.pending_for(outsider["name"]) == ([], 0)
    assert proposals.pending_for("") == ([], 0)
    assert proposals.pending_for(sysadmin["name"])[1] == 2


@_mark
def test_the_page_lists_the_open_proposals_of_the_editor_and_needs_a_login(app):
    editor, outsider = factories.UserWithToken(), factories.UserWithToken()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"}])
    dataset = factories.Dataset(owner_org=org["id"], title="Badplatser",   # the text the proposal was made from
                                tags=[{"name": "badplats"}, {"name": "vatten"}])
    _stored(dataset["id"])
    app.get("/ai-translation/proposals", status=403)
    html = app.get("/ai-translation/proposals", headers={"Authorization": editor["token"]}).get_data(as_text=True)
    assert "Bathing sites" in html and "Machine-translated: check before applying" in html
    assert 'name="edit__' in html and "Badplatser" in html and html.count("data-proposal=") == 1
    assert "I have read this and it can be applied" in html
    # Someone who may not edit the dataset sees nothing of it.
    html = app.get("/ai-translation/proposals", headers={"Authorization": outsider["token"]}).get_data(as_text=True)
    assert "data-nothing-to-review" in html and "Badplatser" not in html
    # The language names follow the page, not the language the proposal was stored in (the command stores English).
    html = app.get("/sv/ai-translation/proposals", headers={"Authorization": editor["token"]}).get_data(as_text=True)
    assert "Title, engelska" in html and "Title, svenska" in html and "Översättningsförslag" in html
    assert ", English<" not in html and ", Swedish<" not in html


@_mark
def test_the_page_names_the_field_as_the_schema_does_not_as_the_command_stored_it(app, monkeypatch):
    # The command stored "Title" (its own language); the schema's label is "Titel" (browser test 2026-11-26).
    monkeypatch.setattr("ckanext.ai_translation.schema.active_profile", lambda: PROFILE)
    editor = factories.UserWithToken()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"}])
    _stored(factories.Dataset(owner_org=org["id"], title="Badplatser")["id"])
    html = app.get("/sv/ai-translation/proposals", headers={"Authorization": editor["token"]}).get_data(as_text=True)
    assert "Titel, engelska" in html and "Title, engelska" not in html


@_mark
def test_deciding_through_the_page_uses_the_edited_text_and_only_the_ticked(app, monkeypatch):
    editor = factories.UserWithToken()
    calls = []
    monkeypatch.setattr(proposals, "apply", lambda user, pid, edits=None: calls.append((user, pid, edits)))
    monkeypatch.setattr(proposals, "reject", lambda user, pid: calls.append(("reject", user, pid)))
    key = proposals.edit_key(SUGGESTIONS[0])
    headers = {"Authorization": editor["token"]}
    # Without its "I have read this" box ticked, a proposal is not applied (the browser test 2026-11-22 found it was).
    flashed = []
    monkeypatch.setattr(toolkit.h, "flash_error", flashed.append)
    app.post("/ai-translation/proposals/decide", headers=headers, data={"apply_one": "p1"})
    assert calls == [] and "I have read this and it can be applied" in flashed[0]
    app.post("/ai-translation/proposals/decide", headers=headers,
             data={"apply_one": "p1", "ticked": "p1", "edit__p1__" + key: "Bathing places", "edit__p2__" + key: "ignored"})
    app.post("/ai-translation/proposals/decide", headers=headers, data={"apply_ticked": "1", "ticked": ["p2", "p3"]})
    app.post("/ai-translation/proposals/decide", headers=headers, data={"reject_one": "p4"})
    assert calls == [(editor["name"], "p1", {key: "Bathing places"}), (editor["name"], "p2", {}),
                     (editor["name"], "p3", {}), ("reject", editor["name"], "p4")]
    app.post("/ai-translation/proposals/decide", status=403, data={"apply_one": "p1"})
    assert len(calls) == 4


@_mark
def test_a_script_gets_the_decision_as_json_and_the_editor_stays_on_the_page(app, monkeypatch):
    editor = factories.UserWithToken()
    calls = []
    monkeypatch.setattr(proposals, "apply", lambda user, pid, edits=None: calls.append(pid))
    headers = {"Authorization": editor["token"], "Accept": "application/json"}
    answer = app.post("/ai-translation/proposals/decide", headers=headers, data={"apply_one": "p1"}).json
    assert calls == [] and answer["done"] is False and "I have read this" in answer["errors"][0]
    answer = app.post("/ai-translation/proposals/decide", headers=headers,
                      data={"apply_one": "p1", "ticked": "p1"}).json
    assert calls == ["p1"] and answer == {"done": True, "messages": ["1 translation applied."], "errors": []}


@_mark
def test_without_scripts_a_decision_returns_to_the_page_it_came_from(app, monkeypatch):
    sysadmin = factories.SysadminWithToken()
    headers = {"Authorization": sysadmin["token"]}
    item = _stored(factories.Dataset()["id"])
    page = app.get("/ckan-admin/ai-translation/proposals", headers=headers).get_data(as_text=True)
    assert 'name="back" value="admin"' in page and 'data-proposal="%s"' % item.id in page
    monkeypatch.setattr(proposals, "reject", lambda user, pid: None)
    for back, target in (("admin", "/ckan-admin/ai-translation/proposals"), ("", "/ai-translation/proposals")):
        response = app.post("/ai-translation/proposals/decide", headers=headers, follow_redirects=False,
                            data={"reject_one": item.id, "back": back})
        assert response.headers["Location"].split("?")[0].endswith(target)


@_mark
def test_a_later_page_starts_earlier_by_the_proposals_decided_before_it(app):
    sysadmin = factories.SysadminWithToken()
    items = [_stored(factories.Dataset()["id"]) for _ in range(3)]
    newest_first = [item.id for item in reversed(items)]
    assert [r.id for r in proposals.pending_for(sysadmin["name"], 2, 2)[0]] == newest_first[2:]
    assert [r.id for r in proposals.pending_for(sysadmin["name"], 2, 2, shift=1)[0]] == newest_first[1:]
    # An odd page number in the address is page 1, not an error ("²" passes isdigit()).
    headers = {"Authorization": sysadmin["token"]}
    app.get("/ai-translation/proposals?page=%C2%B2&shift=x", headers=headers, status=200)


@_mark
def test_an_outsider_posting_to_the_page_changes_nothing(app):
    outsider = factories.UserWithToken()
    org = factories.Organization()
    dataset = factories.Dataset(owner_org=org["id"])
    item = _stored(dataset["id"])
    app.post("/ai-translation/proposals/decide", headers={"Authorization": outsider["token"]},
             data={"apply_one": item.id, "ticked": item.id})
    app.post("/ai-translation/proposals/decide", headers={"Authorization": outsider["token"]},
             data={"reject_one": item.id})
    assert _all()[0].status == PENDING


# --- The command -------------------------------------------------------------------------------------------------------

@_mark
def test_the_command_stores_proposals_and_saves_nothing_to_a_dataset(monkeypatch):
    fake = FakeCkan(monkeypatch)
    monkeypatch.setattr("ckanext.ai_translation.schema.active_profile", lambda: PROFILE)
    monkeypatch.setattr("ckanext.ai_translation.ai.ready", lambda: True)
    result = CliRunner().invoke(cli.ai_translation, ["propose", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "would propose: badplatser" in result.output and fake.translated == 0 and _all() == []
    result = CliRunner().invoke(cli.ai_translation, ["propose", "--pause", "0"])
    assert result.exit_code == 0, result.output
    assert "proposed: badplatser" in result.output and "1 proposal(s) stored" in result.output
    assert fake.translated == 1 and fake.patches == [] and [i.status for i in _all()] == [PENDING]
    # Run again: the same source text already has an open proposal, so nothing is asked.
    result = CliRunner().invoke(cli.ai_translation, ["propose", "--pause", "0"])
    assert fake.translated == 1 and "0 proposal(s) stored" in result.output
    assert fake.searches[-1]["include_private"] is True
    CliRunner().invoke(cli.ai_translation, ["propose", "--pause", "0", "--public-only"])
    assert fake.searches[-1]["include_private"] is False   # a review 2026-12-13: private texts need not go to the AI
    # Made private after the search (the index is behind): read again just before the call, and left out (Codex 2026-12-13).
    fake.dataset = _dataset(private=True, title="Badplatser 2")
    before = fake.translated
    result = CliRunner().invoke(cli.ai_translation, ["propose", "--pause", "0", "--public-only"])
    assert fake.translated == before and "private" in result.output


@_mark
def test_the_command_asks_for_nothing_without_an_ai_connection(monkeypatch):
    fake = FakeCkan(monkeypatch)
    monkeypatch.setattr("ckanext.ai_translation.schema.active_profile", lambda: PROFILE)
    monkeypatch.setattr("ckanext.ai_translation.ai.problem", lambda: "No AI model is chosen.")
    result = CliRunner().invoke(cli.ai_translation, ["propose"])
    assert result.exit_code == 1 and "No AI model is chosen." in result.output
    assert fake.translated == 0 and _all() == []


# --- The setup check ---------------------------------------------------------------------------------------------------

def _by_key():
    return {check["key"]: check for check in checks.run_checks()}


@_mark
def test_the_check_finds_the_table_once_the_database_is_upgraded(monkeypatch):
    monkeypatch.setattr("ckanext.ai_translation.schema.active_profile", lambda: PROFILE)
    found = _by_key()
    assert found["database"]["status"] == checks.OK
    assert found["languages"]["status"] == checks.OK and "->" in found["languages"]["detail"]


@pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector")
@pytest.mark.usefixtures("with_plugins", "clean_db")
def test_a_missing_table_is_an_error_that_names_the_command(migrate_db_for):
    migrate_db_for("ai_translation", "base", forward=False)
    try:
        database = _by_key()["database"]
        assert database["status"] == checks.ERROR and "db upgrade -p ai_translation" in database["fix"]
        result = CliRunner().invoke(cli.ai_translation, ["doctor"])
        assert result.exit_code == 1 and "db upgrade -p ai_translation" in result.output
    finally:
        migrate_db_for("ai_translation")


@_mark
@pytest.mark.ckan_config("ckanext.ai_connector.model", "")
def test_without_an_ai_model_the_check_says_so_and_shows_no_key():
    ai_check = _by_key()["ai_connector"]
    assert ai_check["status"] == checks.WARN and "No translations can be suggested." in ai_check["detail"]


@_mark
def test_without_a_schema_the_check_says_there_is_nothing_to_translate(monkeypatch):
    from ckanext.ai_translation.schema import TranslationProfile

    monkeypatch.setattr("ckanext.ai_translation.schema.active_profile", lambda: TranslationProfile(name="none"))
    assert _by_key()["languages"]["status"] == checks.WARN


@_mark
def test_the_check_reports_the_workers_and_the_limits_reached_today(monkeypatch):
    from ckanext.ai_translation import jobs, limits

    monkeypatch.setattr(limits, "connection", lambda: object())
    monkeypatch.setattr(limits, "hits_today", lambda redis: {"rate_limited": 2})
    monkeypatch.setattr(limits, "in_use", lambda redis: 1)
    monkeypatch.setattr(jobs, "worker_silences", lambda queue_name=jobs.QUEUE: [10])
    monkeypatch.setattr("ckan.lib.jobs.get_queue", lambda name: [])
    background = _by_key()["background"]
    assert background["status"] == checks.WARN and "rate_limited" not in background["detail"]
    assert "Limits reached today" in background["detail"] and "10 s ago" in background["detail"]
    monkeypatch.setattr(limits, "hits_today", lambda redis: {})
    assert _by_key()["background"]["status"] == checks.OK
    monkeypatch.setattr(jobs, "worker_silences", lambda queue_name=jobs.QUEUE: [10, 75])   # one missed a beat
    background = _by_key()["background"]
    assert background["status"] == checks.WARN and "probably stopped" in background["detail"]
    monkeypatch.setattr(limits, "hits_today", lambda redis: {"busy": 1})
    background = _by_key()["background"]   # the limits are not hidden by it
    assert "probably stopped" in background["detail"] and "Limits reached today" in background["detail"]
    monkeypatch.setattr(limits, "hits_today", lambda redis: {})
    monkeypatch.setattr(jobs, "mode", lambda: "off")
    background = _by_key()["background"]   # off: requests run in the page, a worker does not matter
    assert background["status"] == checks.OK and "Off" in background["detail"]
    monkeypatch.setattr(jobs, "mode", lambda: "auto")
    monkeypatch.setattr(limits, "hits_today", lambda redis: {"rate_limited": 2})
    monkeypatch.setattr(jobs, "worker_silences", lambda queue_name=jobs.QUEUE: [])
    monkeypatch.setattr(jobs, "mode", lambda: "on")
    background = _by_key()["background"]
    assert background["status"] == checks.ERROR and "ai-translation worker" in background["fix"]
    # A queue nobody works is the error also on a day when limits were reached (that very queue reaches them).
    monkeypatch.setattr(limits, "hits_today", lambda redis: {"user_quota": 1})
    assert _by_key()["background"]["status"] == checks.ERROR


# --- Review findings (2026-11-22) --------------------------------------------------------------------------------------

@_mark
def test_an_existing_translation_is_not_replaced_unless_outdated_ones_are_asked_for(monkeypatch):
    fake = FakeCkan(monkeypatch, dataset=_dataset(english="Handwritten title"))
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    assert [s["target_field"] for s in proposals.suggestions_of(item)] == ["keywords_translated"]
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE, include_outdated=True)
    assert [s["target_field"] for s in proposals.suggestions_of(item)] == ["title_translated", "keywords_translated"]
    # Only the title was missing and it is the same in both languages: nothing at all to propose.
    complete = _dataset(keywords_translated={"sv": ["badplats"], "en": ["bathing site"]})
    fake.dataset = complete
    monkeypatch.setattr(proposals, "_translate", lambda c, i, missing_only=True: {"suggestions": [
        dict(SUGGESTIONS[0], suggested_value="Badplatser"), dict(SUGGESTIONS[1])]})
    assert proposals.propose({"user": "site"}, complete, PROFILE) is None


@_mark
def test_a_language_that_failed_is_reported_and_asked_for_again_once_the_proposal_is_applied(monkeypatch):
    fake = FakeCkan(monkeypatch)
    monkeypatch.setattr(proposals, "_translate", lambda c, i, missing_only=True: {
        "suggestions": [dict(SUGGESTIONS[0])], "failed": [{"language": "fi", "error": "busy"}]})
    failed = []
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE, failed=failed)
    assert failed == ["fi"] and item.status == PENDING
    assert list(proposals.candidates({"user": "site"}, PROFILE)) == []   # open: the editor decides first
    proposals.apply("editor", item.id)
    # Applied, and the keywords are still missing (here: as the failed language would be): asked for again.
    assert [d["id"] for d in proposals.candidates({"user": "site"}, PROFILE)] == ["d-1"]


@_mark
def test_no_user_may_not_apply_or_reject_even_where_access_would_be_granted(monkeypatch):
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    for action in (proposals.apply, proposals.reject):
        with pytest.raises(proposals.ProposalError, match="may not edit"):
            action("", item.id)
        with pytest.raises(proposals.ProposalError, match="may not edit"):
            action(None, item.id)
    assert fake.patches == [] and _all()[0].status == PENDING


@_mark
def test_a_save_refused_by_ckan_leaves_the_proposal_open(monkeypatch):
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    real = proposals.toolkit.get_action

    def refusing(name):
        if name == "package_patch":
            def call(context, data):
                raise toolkit.NotAuthorized()
            return call
        return real(name)

    monkeypatch.setattr(proposals.toolkit, "get_action", refusing)
    with pytest.raises(proposals.ProposalError, match="may not edit"):
        proposals.apply("editor", item.id)
    assert _all()[0].status == PENDING


def test_the_ai_call_goes_through_the_shared_limits_without_a_persons_quota(monkeypatch):
    from ckanext.ai_translation import actions, jobs

    calls = []
    monkeypatch.setattr(actions, "prepare_translation", lambda context, data: calls.append(("prepare", context, data))
                        or {"kind": "translate", "package_id": data["id"]})
    monkeypatch.setattr(jobs, "run_spec", lambda spec: calls.append(("run", spec)) or {"suggestions": []})
    monkeypatch.setattr(jobs, "run_inline", lambda *a, **k: pytest.fail("a person's quota is not for the command"))
    context = {"user": "site", "ignore_auth": True}
    assert proposals._translate(context, "d-1") == {"suggestions": []}
    assert calls == [("prepare", context, {"id": "d-1", "missing_only": True}), ("run", {"kind": "translate", "package_id": "d-1"})]


@_mark
def test_the_command_stops_at_the_limit(monkeypatch):
    FakeCkan(monkeypatch)
    monkeypatch.setattr("ckanext.ai_translation.schema.active_profile", lambda: PROFILE)
    second = _dataset(id="d-2", name="cykelvagar", title="Cykelvägar")
    monkeypatch.setattr(proposals, "candidates", lambda *a, **k: iter([_dataset(), second]))
    result = CliRunner().invoke(cli.ai_translation, ["propose", "--dry-run", "--limit", "1"])
    assert "would propose: badplatser" in result.output and "cykelvagar" not in result.output
    assert "Stopped at --limit 1" in result.output


@_mark
def test_after_the_last_page_is_decided_the_page_before_it_is_shown(app):
    editor = factories.UserWithToken()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"}])
    dataset = factories.Dataset(owner_org=org["id"])
    _stored(dataset["id"])
    response = app.get("/ai-translation/proposals?page=2", headers={"Authorization": editor["token"]},
                       follow_redirects=False)
    assert response.status_code == 302 and "page=1" in response.headers["Location"]


@_mark
def test_a_translation_changed_since_the_proposal_is_not_overwritten(monkeypatch):
    """Used in the dataset form and saved, the title is the editor's: applying the proposal later keeps it."""
    fake = FakeCkan(monkeypatch)
    item = proposals.propose({"user": "site"}, fake.dataset, PROFILE)
    assert [s["current_value"] for s in proposals.suggestions_of(item)] == ["", ""]
    fake.dataset = _dataset(english="Bathing spots (edited)")
    proposals.apply("editor", item.id)
    [patch] = fake.patches
    assert "title_translated" not in patch                    # the editor's title stays
    assert patch["keywords_translated"]["en"] == ["bathing site", "water"]   # keywords are added

    # Nothing left to apply: refused, and the proposal is closed.
    item = proposals.propose({"user": "site"}, _dataset(), PROFILE)
    fake.dataset = _dataset(english="Bathing spots")
    only_title = json.dumps([dict(proposals.suggestions_of(item)[0])])
    item.suggestions = only_title
    ckan_model.Session.commit()
    with pytest.raises(proposals.ProposalError):
        proposals.apply("editor", item.id)
    assert ckan_model.Session.get(TranslationProposal, item.id).status == STALE


@_mark
def test_the_page_offers_no_apply_for_a_proposal_made_from_text_the_dataset_no_longer_has(app):
    """A review 2026-12-13: the page offered such a proposal, and Apply then refused it, or left out fields quietly."""
    editor = factories.UserWithToken()
    org = factories.Organization(users=[{"name": editor["name"], "capacity": "editor"}])
    dataset = factories.Dataset(owner_org=org["id"], title="Bathing sites")
    _stored(dataset["id"], digest="made-from-another-text")
    html = app.get("/ai-translation/proposals", headers={"Authorization": editor["token"]}).get_data(as_text=True)
    assert "has changed since this was proposed" in html
    assert 'name="apply_one"' not in html and 'name="edit__' not in html and 'name="reject_one"' in html


@_mark
def test_a_deleted_datasets_proposal_is_not_listed():
    """A review 2026-12-13: a sysadmin and the editors could still open a deleted dataset, so its proposal stayed."""
    sysadmin = factories.Sysadmin()
    kept, gone = factories.Dataset(), factories.Dataset()
    _stored(kept["id"]), _stored(gone["id"])
    toolkit.get_action("package_delete")({"user": sysadmin["name"]}, {"id": gone["id"]})
    rows, total = proposals.pending_for(sysadmin["name"])
    assert total == 1 and [row.package_id for row in rows] == [kept["id"]]

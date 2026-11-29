"""The public contract (api.py, version 1): what is public, and what each function gives. Other extensions rely on the
shapes tested here; changing one is a new API version."""

import pytest

from ckanext.ai_translation import ai, api, schema
from ckanext.ai_translation.rules import MISSING, OUTDATED, source_digest
from ckanext.ai_translation.tests.test_translate import PROFILE

pytestmark = [pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector"),
              pytest.mark.usefixtures("with_plugins")]


@pytest.fixture
def translating(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: PROFILE)


@pytest.fixture
def no_translation(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: schema.TranslationProfile())


def test_only_the_contract_is_public():
    assert api.API_VERSION == 1
    assert sorted(api.__all__) == sorted(["API_VERSION", "languages", "source_language", "findings", "is_ready"])
    for name in api.__all__:
        assert hasattr(api, name)


@pytest.mark.usefixtures("translating")
def test_languages_and_source_language_come_from_the_schema():
    assert api.languages() == [{"code": "en", "label": "English"}]
    assert api.source_language() == "sv"


@pytest.mark.usefixtures("translating")
def test_findings_are_plain_dicts_with_the_contracts_keys():
    dataset = {"title": "Badplatser", "title_translated": {"sv": "Badplatser"}, "notes": "",
               "tag_string": "bad", "keywords_translated": {"en": ["bathing"]},
               "translation_hashes": '{"keywords_translated:en": "%s"}' % source_digest(["vatten"])}
    found = api.findings(dataset)
    assert all(set(item) == {"field", "label", "severity", "code", "message", "source"} for item in found)
    by_field = {item["field"]: item for item in found}
    assert by_field["title_translated"]["code"] == MISSING
    assert by_field["title_translated"]["severity"] == "info"       # English is recommended in the schema
    assert by_field["title_translated"]["label"] == "Titel"
    assert by_field["keywords_translated"]["code"] == OUTDATED      # the keywords changed since the translation
    assert by_field["keywords_translated"]["severity"] == "warning"
    assert "notes_translated" not in by_field                       # no source text, nothing to translate


@pytest.mark.usefixtures("no_translation")
def test_without_translation_everything_is_empty_and_the_portal_language_is_the_source():
    assert api.languages() == []
    assert api.findings({"title": "x"}) == []
    assert api.is_ready() is False
    assert api.source_language() == "en"   # ckan.locale_default in the tests


def test_nothing_raises_when_the_schema_cannot_be_read(monkeypatch):
    def broken():
        raise ValueError("no schema")
    monkeypatch.setattr(schema, "active_profile", broken)
    assert api.languages() == []
    assert api.findings({"title": "x"}) == []
    assert api.is_ready() is False
    assert api.source_language() == "en"


@pytest.mark.usefixtures("translating")
def test_findings_take_only_a_dataset_dict():
    assert api.findings(None) == []
    assert api.findings("title") == []


@pytest.mark.usefixtures("translating")
def test_ready_needs_the_ai_connection(monkeypatch):
    monkeypatch.setattr(ai, "ready", lambda: True)
    assert api.is_ready() is True
    monkeypatch.setattr(ai, "ready", lambda: False)
    assert api.is_ready() is False

"""The keywords in the page's language: index, tag row, links and facet (keyword_tags.py; browser test 2026-11-26)."""

import json

import pytest
from ckan.plugins import toolkit
from ckan.tests import factories

from ckanext.ai_translation import keyword_tags, schema
from ckanext.ai_translation.tests.test_translate import PROFILE

FIELD = "vocab_keywords_translated_en"

pytestmark = pytest.mark.usefixtures("with_plugins")


@pytest.fixture
def translating(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: PROFILE)


def test_the_index_field_is_one_per_language():
    assert keyword_tags.index_field("keywords_translated", "en") == FIELD
    assert keyword_tags.index_field("keywords_translated", "pt-BR") == "vocab_keywords_translated_pt_BR"


@pytest.mark.usefixtures("translating")
def test_each_target_language_is_indexed_from_the_validated_dataset():
    validated = {"keywords_translated": {"en": ["map", "noise", "map"]}, "tags": [{"name": "karta"}]}
    indexed = keyword_tags.add_to_index({"validated_data_dict": json.dumps(validated)})
    assert indexed[FIELD] == ["map", "noise"]
    # No keywords in the language: no field.
    assert FIELD not in keyword_tags.add_to_index({"validated_data_dict": json.dumps({"keywords_translated": {}})})


def test_nothing_is_indexed_when_the_schema_does_not_translate_the_keywords(monkeypatch):
    from ckanext.ai_translation.schema import TranslationProfile

    monkeypatch.setattr(schema, "active_profile", lambda: TranslationProfile(name="none"))
    data = {"validated_data_dict": json.dumps({"keywords_translated": {"en": ["map"]}})}
    assert FIELD not in keyword_tags.add_to_index(data)
    assert keyword_tags.facets({"tags": "Tags"}) == {"tags": "Tags"}


@pytest.mark.usefixtures("translating")
def test_the_language_facet_stands_next_to_the_tags_facet(app, monkeypatch):
    monkeypatch.setattr(keyword_tags, "ui_language", lambda: "en")
    with app.flask_app.test_request_context("/dataset/"):
        assert list(keyword_tags.facets({"organization": "O", "tags": "Tags", "res_format": "F"})) == [
            "organization", "tags", FIELD, "res_format"]
    monkeypatch.setattr(keyword_tags, "ui_language", lambda: "sv")
    with app.flask_app.test_request_context("/dataset/"):
        assert list(keyword_tags.facets({"tags": "Taggar"})) == ["tags"]
    with app.flask_app.test_request_context("/dataset/?%s=noise" % FIELD):   # the language was switched on a search
        assert list(keyword_tags.facets({"tags": "Taggar"})) == ["tags", FIELD]


def _dataset():
    org = factories.Organization()
    return factories.Dataset(owner_org=org["id"], tags=[{"name": "karta"}, {"name": "buller"}],
                             extras=[{"key": "keywords_translated",
                                      "value": json.dumps({"en": ["map", "noise"]})}])


@pytest.mark.usefixtures("translating", "clean_db", "clean_index")
def test_the_english_keywords_are_searchable_in_their_own_field():
    dataset = _dataset()
    found = toolkit.get_action("package_search")({}, {"fq": '%s:"noise"' % FIELD})
    assert [d["id"] for d in found["results"]] == [dataset["id"]]
    assert toolkit.get_action("package_search")({}, {"fq": 'tags:"noise"'})["count"] == 0


@pytest.mark.usefixtures("translating", "clean_db", "clean_index")
def test_the_tag_row_follows_the_page_language(app):
    dataset = _dataset()
    english = app.get("/dataset/%s" % dataset["name"]).get_data(as_text=True)
    assert "%s=noise" % FIELD in english and ">noise<" in english
    assert "tags=karta" not in english
    swedish = app.get("/sv/dataset/%s" % dataset["name"]).get_data(as_text=True)
    assert "tags=karta" in swedish and FIELD not in swedish


@pytest.mark.usefixtures("translating", "clean_db", "clean_index")
def test_a_dataset_without_keywords_in_the_page_language_keeps_its_tags(app):
    org = factories.Organization()
    dataset = factories.Dataset(owner_org=org["id"], tags=[{"name": "karta"}])
    html = app.get("/dataset/%s" % dataset["name"]).get_data(as_text=True)
    assert "tags=karta" in html and FIELD not in html


@pytest.mark.usefixtures("translating", "clean_db", "clean_index")
def test_the_search_link_finds_the_dataset_and_every_filter_has_a_title(app):
    dataset = _dataset()
    html = app.get("/dataset/?%s=noise" % FIELD).get_data(as_text=True)
    assert dataset["name"] in html
    assert "None:" not in html   # the applied filter has its facet's title
    assert "%s=map" % FIELD in html   # the English keywords' facet
    # CKAN's tags still filter, with their title, on the English page and on the Swedish one.
    for page in ("/dataset/?tags=karta", "/sv/dataset/?tags=karta", "/sv/dataset/?%s=noise" % FIELD):
        html = app.get(page).get_data(as_text=True)
        assert dataset["name"] in html and "None:" not in html, page


@pytest.mark.usefixtures("translating", "clean_db", "clean_index")
def test_the_organization_page_has_the_language_facet(app):
    dataset = _dataset()
    html = app.get("/organization/%s" % dataset["owner_org"]).get_data(as_text=True)
    assert "%s=map" % FIELD in html and "tags=karta" in html


@pytest.mark.usefixtures("translating", "clean_db", "clean_index")
def test_the_popular_keywords_are_the_page_languages_among_the_public_datasets(app, monkeypatch):
    _dataset()
    org = factories.Organization()
    factories.Dataset(owner_org=org["id"], private=True,
                      extras=[{"key": "keywords_translated", "value": json.dumps({"en": ["secret", "noise"]})}])
    factories.Dataset(owner_org=org["id"],
                      extras=[{"key": "keywords_translated", "value": json.dumps({"en": ["noise"]})}])
    monkeypatch.setattr(keyword_tags, "ui_language", lambda: "en")
    with app.flask_app.test_request_context("/"):
        popular = toolkit.h.ai_translation_popular_keywords(12)   # the helper a theme calls
    assert [(word["name"], word["display_name"], word["count"]) for word in popular] == [
        ("noise", "noise", 2), ("map", "map", 1)]
    assert popular[0]["url"] == "/dataset/?%s=noise" % FIELD
    with app.flask_app.test_request_context("/"):
        assert keyword_tags.popular_keywords(1) == popular[:1]
    monkeypatch.setattr(keyword_tags, "ui_language", lambda: "sv")   # the source language: the theme shows CKAN's tags
    with app.flask_app.test_request_context("/sv/"):
        assert keyword_tags.popular_keywords(12) is None

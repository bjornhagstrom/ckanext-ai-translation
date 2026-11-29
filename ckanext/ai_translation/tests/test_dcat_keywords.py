"""The translated keywords in the DCAT export (dcat_keywords.py): what the page shows is what is exported."""

import json

import pytest

pytest.importorskip("ckanext.dcat")

from rdflib import Literal, URIRef  # noqa: E402

from ckanext.dcat.processors import RDFSerializer  # noqa: E402
from ckanext.dcat.profiles import DCAT  # noqa: E402

from ckanext.ai_translation import dcat_keywords, schema  # noqa: E402
from ckanext.ai_translation.tests.test_translate import PROFILE  # noqa: E402

pytestmark = pytest.mark.usefixtures("with_request_context")

DATASET = {
    "id": "4b6fe9ca-dd7a-4e5f-b9d3-2f7d0c3f7a11", "name": "buller", "title": "Buller", "notes": "",
    "tags": [{"name": "karta"}, {"name": "buller"}],
    "extras": [{"key": "keywords_translated", "value": json.dumps({"en": ["map", "noise"]})}],
}


def _keywords(profiles, dataset=DATASET):
    serializer = RDFSerializer(profiles=profiles)
    ref = serializer.graph_from_dataset(dataset)
    return set(serializer.g.objects(URIRef(str(ref)), DCAT.keyword))


def test_the_language_tag_is_bcp_47():
    assert dcat_keywords.language_tag("pt_BR") == "pt-BR"
    assert dcat_keywords.language_tag("en") == "en"


def test_each_target_languages_keywords_are_exported_with_their_language(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: PROFILE)
    found = _keywords(["euro_dcat_ap_3", "ai_translation_keywords"])
    assert {Literal("map", lang="en"), Literal("noise", lang="en")} <= found
    assert {Literal("karta"), Literal("buller")} <= found   # ckanext-dcat's own, from the tags
    assert len(found) == 4


def test_without_the_profile_only_the_tags_are_exported(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: PROFILE)
    assert _keywords(["euro_dcat_ap_3"]) == {Literal("karta"), Literal("buller")}


def test_nothing_is_added_when_the_schema_does_not_translate_the_keywords(monkeypatch):
    from ckanext.ai_translation.schema import TranslationProfile

    monkeypatch.setattr(schema, "active_profile", lambda: TranslationProfile(name="none"))
    assert _keywords(["euro_dcat_ap_3", "ai_translation_keywords"]) == {Literal("karta"), Literal("buller")}


def test_the_keywords_are_exported_in_the_form_package_show_gives_with_scheming(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", lambda: PROFILE)
    dataset = dict(DATASET, extras=[], keywords_translated={"en": ["map", "noise"]})
    found = _keywords(["euro_dcat_ap_3", "ai_translation_keywords"], dataset)
    assert {Literal("map", lang="en"), Literal("noise", lang="en")} <= found


def _tags_translated_profile():
    from dataclasses import replace

    return replace(PROFILE, translation_targets=dict(PROFILE.translation_targets, tag_string="tags_translated"))


def test_nothing_is_added_when_ckanext_dcat_writes_tags_translated_itself(monkeypatch):
    monkeypatch.setattr(schema, "active_profile", _tags_translated_profile)
    dataset = dict(DATASET, extras=[], tags_translated={"sv": ["karta"], "en": ["map"]})
    assert _keywords(["euro_dcat_ap_3", "ai_translation_keywords"], dataset) == _keywords(["euro_dcat_ap_3"], dataset)
    assert Literal("map", lang="en") in _keywords(["euro_dcat_ap_3"], dataset)


def test_tags_translated_kept_as_an_extra_is_exported_by_the_profile(monkeypatch):
    # Without ckanext-scheming the field is an extra, which ckanext-dcat does not read; the page shows it.
    monkeypatch.setattr(schema, "active_profile", _tags_translated_profile)
    dataset = dict(DATASET, extras=[{"key": "tags_translated", "value": json.dumps({"en": ["map"]})}])
    assert Literal("map", lang="en") in _keywords(["euro_dcat_ap_3", "ai_translation_keywords"], dataset)

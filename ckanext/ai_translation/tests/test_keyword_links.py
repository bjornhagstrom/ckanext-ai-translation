"""The keyword links in a real portal with ckanext-scheming and ckanext-fluent (browser test 2026-11-27: fluent's row of the
translated keywords linked to a search on CKAN's tags, which found nothing)."""

import pytest
from ckan.plugins import toolkit
from ckan.tests import factories

pytestmark = [pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector scheming_datasets fluent"),
              pytest.mark.ckan_config("scheming.presets", "ckanext.scheming:presets.json ckanext.fluent:presets.json"),
              pytest.mark.ckan_config("scheming.dataset_schemas", "ckanext.ai_translation.examples:fluent_schema.yaml"),
              pytest.mark.usefixtures("with_plugins", "clean_db", "clean_index")]


@pytest.fixture(scope="module", autouse=True)
def _no_scheming_after_this_module():
    """Unloaded, ckanext-scheming keeps its plugin instance (and so its schema) on its class: the next module's tests,
    without scheming, would get this schema's translation settings."""
    yield
    from ckanext.scheming import plugins as scheming

    scheming.SchemingDatasetsPlugin.instance = None


# The example schema: the source language is English, Swedish the target language.
FIELD = "vocab_keywords_translated_sv"


def _dataset():
    return factories.Dataset(owner_org=factories.Organization()["id"], tags=[{"name": "map"}, {"name": "noise"}],
                             title_translated={"en": "Noise", "sv": "Buller"},
                             notes_translated={"en": "Noise.", "sv": "Buller."},
                             keywords_translated={"sv": ["karta", "buller"]})


def test_the_translated_keyword_row_links_to_its_languages_search(app):
    dataset = _dataset()
    for path in ("/dataset/%s" % dataset["name"], "/sv/dataset/%s" % dataset["name"]):
        html = app.get(path).get_data(as_text=True)
        assert 'href="%s?%s=karta"' % ("/sv/dataset/" if path.startswith("/sv") else "/dataset/", FIELD) in html, path
        assert "tags=karta" not in html, path


def test_the_link_finds_the_dataset(app):
    dataset = _dataset()
    found = toolkit.get_action("package_search")({}, {"fq": '%s:"karta"' % FIELD})
    assert [d["name"] for d in found["results"]] == [dataset["name"]]


def test_the_source_languages_tags_keep_ckans_links(app):
    dataset = _dataset()
    html = app.get("/dataset/%s" % dataset["name"]).get_data(as_text=True)
    assert 'href="/dataset/?tags=map"' in html


def test_the_source_languages_words_in_the_field_keep_fluents_own_links(app):
    # On the source language's page fluent shows the source language's words, which have no index field of their own.
    dataset = factories.Dataset(owner_org=factories.Organization()["id"], tags=[{"name": "map"}],
                                title_translated={"en": "Noise", "sv": "Buller"},
                                notes_translated={"en": "Noise.", "sv": "Buller."},
                                keywords_translated={"en": ["noise"], "sv": ["buller"]})
    english = app.get("/dataset/%s" % dataset["name"]).get_data(as_text=True)
    assert 'href="/dataset/?tags=noise"' in english and "vocab_keywords_translated_en" not in english
    swedish = app.get("/sv/dataset/%s" % dataset["name"]).get_data(as_text=True)
    assert 'href="/sv/dataset/?%s=buller"' % FIELD in swedish

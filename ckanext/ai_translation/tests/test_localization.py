"""Which language a label or name is shown in: the page's, then the portal's, then English."""

import pytest

from ckanext.ai_translation import localization
from ckanext.ai_translation.localization import language_name, pick_language
from ckanext.ai_translation.schema import build_profile

TEXTS = {"sv": "Titel", "fi": "Otsikko", "en": "Title", "de": ""}


@pytest.mark.ckan_config("ckan.locale_default", "fi")
def test_the_portals_language_comes_before_english_and_the_page_before_both(monkeypatch):
    monkeypatch.setattr(localization, "ui_language", lambda: "en")
    assert pick_language(TEXTS, page=False) == "Otsikko"
    assert pick_language(TEXTS) == "Title"   # the page's language first
    monkeypatch.setattr(localization, "ui_language", lambda: "sv_SE")
    assert pick_language(TEXTS) == "Titel"   # sv_SE matches sv


@pytest.mark.ckan_config("ckan.locale_default", "de")
def test_an_empty_text_is_passed_over_and_anything_else_falls_back(monkeypatch):
    monkeypatch.setattr(localization, "ui_language", lambda: "de")
    assert pick_language(TEXTS) == "Title"
    assert pick_language({"sv": "Bara svenska"}) == "Bara svenska"
    assert pick_language({}, default="name") == "name" and pick_language("plain") == "plain"


def test_a_field_label_in_a_finding_follows_the_page(monkeypatch):
    profile = build_profile({"dataset_fields": [
        {"field_name": "title"}, {"field_name": "title_translated", "label": {"en": "Title", "sv": "Titel"}}]})
    monkeypatch.setattr(localization, "ui_language", lambda: "sv_SE")
    assert profile.label("title") == "Titel"


def test_a_language_is_named_in_the_pages_language():
    assert language_name("en", "sv") == "engelska"
    assert language_name("sv", "en") == "Swedish"
    assert language_name("pt-BR", "en").startswith("Portuguese")
    assert language_name("not a code", "en") == "not a code"

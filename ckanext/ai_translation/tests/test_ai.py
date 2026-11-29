"""The extension's own AI configuration: its consumer and purpose are declared to ckanext-ai-connector."""

import pytest

from ckanext.ai_connector import purposes

from ckanext.ai_translation import ai

pytestmark = [pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector"), pytest.mark.usefixtures("with_plugins")]


def test_the_extension_declares_its_own_purpose_and_name():
    ai.declare_purposes()
    assert set(purposes.declared()["ai_translation"]) == {"translate"}
    assert purposes.consumer_name("ai_translation") == "AI translation"
    assert purposes.label("ai_translation", "translate") == "Translation of metadata"

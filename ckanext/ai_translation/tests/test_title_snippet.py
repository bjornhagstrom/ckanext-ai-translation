"""The example schema's title snippet: one box per language, and only the first one fills in the dataset's URL
(the browser test 2026-11-22 found that with fluent's own snippet nothing filled it in)."""

import re

import pytest
from ckan.tests import factories

pytestmark = [pytest.mark.ckan_config("ckan.plugins", "ai_translation ai_connector scheming_datasets fluent"),
              pytest.mark.ckan_config("scheming.presets", "ckanext.scheming:presets.json ckanext.fluent:presets.json"),
              pytest.mark.ckan_config("scheming.dataset_schemas", "ckanext.ai_translation.examples:fluent_schema.yaml"),
              pytest.mark.usefixtures("with_plugins", "clean_db")]


def test_only_the_first_title_box_drives_the_url(app):
    sysadmin = factories.SysadminWithToken()
    html = app.get("/dataset/new", headers={"Authorization": sysadmin["token"]}).get_data(as_text=True)
    assert 'name="title_translated-en"' in html and 'name="title_translated-sv"' in html
    targets = re.findall(r'<input[^>]*slug-preview-target[^>]*>', html)
    assert len(targets) == 1 and 'name="title_translated-en"' in targets[0]

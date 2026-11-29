"""The translated keywords in the DCAT export: a profile for ckanext-dcat, ``ai_translation_keywords``.

The dataset page shows the keywords in the page's language (keyword_tags.py), and what the page shows is what is
exported. ckanext-dcat writes a dataset's ``dcat:keyword`` from its tags (in the source language, with no language tag),
or from ``tags_translated`` when the schema has that field. When the schema keeps the translated keywords in another
field (e.g. ``keywords_translated``), add this profile after the portal's own:

    ckanext.dcat.rdf.profiles = euro_dcat_ap_3 ai_translation_keywords

and each target language's keywords are added as ``dcat:keyword`` with their language tag (``"map"@en``). When the
dataset has ``tags_translated`` (ckanext-dcat then writes it), or without a schema that translates the keywords, the
profile adds nothing. It reads no RDF: a
harvested dataset's keywords are the portal's profile's business.

Only importable with ckanext-dcat installed; ckanext-dcat loads it only when the profile is named.
"""

from __future__ import annotations

from rdflib import Literal

from ckanext.dcat.profiles import DCAT, RDFProfile

from ckanext.ai_translation import keyword_tags

# ckanext-dcat writes this field itself, in every language.
DCAT_OWN_FIELD = "tags_translated"


def language_tag(code: str) -> str:
    """A CKAN language code as an RDF language tag: ``pt_BR`` is ``pt-BR``."""
    return str(code).replace("_", "-")


class AITranslationKeywordsProfile(RDFProfile):
    """Adds each target language's keywords as ``dcat:keyword`` with its language tag."""

    def graph_from_dataset(self, dataset_dict, dataset_ref):
        profile = keyword_tags._profile()
        if profile is None:
            return
        if DCAT_OWN_FIELD in (dataset_dict or {}):   # ckanext-dcat's own condition: it has written them, in every language
            return
        target = profile.translation_targets[keyword_tags.KEYWORDS]
        for language in profile.target_languages:
            for word in keyword_tags._keywords(dataset_dict or {}, target, language):
                self.g.add((dataset_ref, DCAT.keyword, Literal(word, lang=language_tag(language))))

    def parse_dataset(self, dataset_dict, dataset_ref):
        return dataset_dict

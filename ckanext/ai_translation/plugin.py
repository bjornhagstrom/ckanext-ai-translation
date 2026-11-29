import os

import ckan.plugins as plugins
import ckan.plugins.toolkit as toolkit

from ckanext.ai_translation import actions, ai, auth, cli, form, jobs, keyword_tags, multilingual, settings, views


@toolkit.blanket.config_declarations
class AITranslationPlugin(plugins.SingletonPlugin):
    """AI translations of dataset metadata into the portal's languages, read and applied by an editor. See README."""

    plugins.implements(plugins.IConfigurer)
    plugins.implements(plugins.ITranslation)
    plugins.implements(plugins.IValidators)
    plugins.implements(plugins.ITemplateHelpers)
    plugins.implements(plugins.IClick)
    plugins.implements(plugins.IBlueprint)
    plugins.implements(plugins.IActions)
    plugins.implements(plugins.IAuthFunctions)
    plugins.implements(plugins.IPackageController, inherit=True)
    plugins.implements(plugins.IFacets, inherit=True)

    # IConfigurer
    def update_config(self, config):
        toolkit.add_template_directory(config, "templates")
        toolkit.add_resource("assets", "ai_translation")
        ai.declare_purposes()

    # IConfigurer: the instruction to the AI, which a sysadmin may change at runtime (see settings.py)
    def update_config_schema(self, schema):
        return settings.update_config_schema(schema)

    # IBlueprint: /ckan-admin/ai-translation (instruction, proposals) and the editors' /ai-translation/proposals
    def get_blueprint(self):
        return views.blueprint

    # IActions: suggestions and findings only; nothing is saved by them
    def get_actions(self):
        return {"ai_translation_translate_dataset": actions.ai_translation_translate_dataset,
                "ai_translation_check": form.ai_translation_check,
                "ai_translation_job_start": jobs.ai_translation_job_start,
                "ai_translation_job_status": jobs.ai_translation_job_status}

    # IAuthFunctions
    def get_auth_functions(self):
        return {"ai_translation_settings": auth.ai_translation_settings}

    # IValidators: the checksum field and the multilingual fields (see rules.py and multilingual.py)
    def get_validators(self):
        from ckanext.ai_translation.rules import translation_state_validator

        return {
            "ai_translation_state": _scheming(translation_state_validator),
            "ai_translation_fluent_from_core": _scheming(multilingual.fluent_from_core),
            "ai_translation_fluent_to_core": _scheming(multilingual.fluent_to_core),
            "ai_translation_fluent_tags_strip": multilingual.fluent_tags_strip,
            "ai_translation_fluent_tags_output": multilingual.fluent_tags_output,
        }

    # ITemplateHelpers
    def get_helpers(self):
        helpers = {"ai_translation_languages": translation_languages,
                   "ai_translation_form_section": form.form_section,
                   "ai_translation_may_review_proposals": form.may_review_proposals,
                   "ai_translation_page_keywords": keyword_tags.page_keywords,
                   "ai_translation_popular_keywords": keyword_tags.popular_keywords,
                   "ai_translation_field_keywords": keyword_tags.field_keywords}
        helpers.update(multilingual.missing_fields_helper())
        return helpers

    # IPackageController: the translated keywords in the search index (keyword_tags.py)
    def before_dataset_index(self, pkg_dict):
        return keyword_tags.add_to_index(pkg_dict)

    # IFacets: on a page in a target language, the tag facet is that language's keywords
    def dataset_facets(self, facets_dict, package_type):
        return keyword_tags.facets(facets_dict)

    def group_facets(self, facets_dict, group_type, package_type):
        return keyword_tags.facets(facets_dict)

    def organization_facets(self, facets_dict, organization_type, package_type):
        return keyword_tags.facets(facets_dict)

    # IClick
    def get_commands(self):
        return cli.get_commands()

    # ITranslation. English is the source language; the Swedish catalogues are compiled from i18n/sv and i18n/sv_SE.
    def i18n_directory(self):
        return os.path.join(os.path.dirname(__file__), "i18n")

    def i18n_locales(self):
        directory = self.i18n_directory()
        return sorted(
            locale for locale in os.listdir(directory)
            if os.path.isfile(os.path.join(directory, locale, "LC_MESSAGES", self.i18n_domain() + ".mo")))

    def i18n_domain(self):
        return "ckanext-ai-translation"


def _scheming(factory):
    """Mark a validator factory as taking the field and schema, without importing scheming (which stays optional)."""
    factory.is_a_scheming_validator = True
    return factory


def translation_languages():
    """The portal's translation languages, ``[{"code": "sv", "label": "Swedish"}]`` with names in the page's language.
    Empty when the schema translates nothing. The same as ``api.languages()``."""
    from ckanext.ai_translation import api

    return api.languages()

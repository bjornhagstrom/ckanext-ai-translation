# Changelog

All notable changes to this project will be documented in this file. The format
is based on Keep a Changelog, and the project follows Semantic Versioning.

## [0.2.2] - 2026-12-21

Nothing to do when upgrading.

### Fixed

- Line breaks alone no longer count as a change. An imported text has LF and the web form sends CRLF, so the first time the
  form was saved every translation with several lines counted as updated, and the warning that it was outdated was lost.
  Checksums and proposals stored before still count.

### Changed

- The release workflow also makes the GitHub release, with the version's section of this file as its text, and stops before it
  publishes if the section is missing.

## [0.2.1] - 2026-12-15

Nothing changes for a portal: how jobs are queued, the checks in CI and the release workflow.

### Changed

- Translation requests are queued with `toolkit.enqueue_job`. Every import from CKAN's internal modules (outside
  `ckan.plugins`) is listed with its reason in `ckan-imports-allowed.txt`, and CI checks the list.
- The release workflow runs the tests on CKAN 2.10, 2.11 and 2.12 and the check of the imports from CKAN before it
  publishes to PyPI. Every action it runs is pinned to a commit.

## [0.2.0] - 2026-12-13

### Changed

- Allows ckanext-ai-connector 0.4 (`>=0.3,<0.5`), whose daily limits for the portal and each extension then apply to
  this extension's calls as well.
- Supports CKAN 2.10 as well, and is tested on it. The status of a translation request was not read on CKAN 2.10, where
  rq gives a job's result as a property, not a method.

### Fixed

- `ckan ai-translation propose` reads every page of the search also when the portal gives fewer rows than asked for
  (`ckan.search.rows_max` below 200). Before, the list ended after the first page.
- Apply saves only the suggestions the page showed. A translation that was there when the page was shown and has been
  emptied since is not filled in with AI text nobody read.
- The forms on this extension's own pages are checked the same way on CKAN 2.10, 2.11 and 2.12.
- With `fluent_required_language` in another language than the main one, a dataset whose main-language box is empty
  gets the required language's text as its title and description, not an empty one.
- A daily limit of ckanext-ai-connector 0.4 reaches the editor in its own words (which limit, who can change it), not
  as a general failure of the AI service.
- **The proposals page offers only what Apply will apply.** A proposal made from a text the dataset no longer has is
  shown with a note and can only be rejected; a suggestion whose translation was changed since is left out. Before, the
  page offered them, and Apply refused the proposal or quietly left out the edited fields.
- `fluent_required_language` is checked in that language's own box, also when it is not the portal's main language
  (the box marked was the required one, the text checked the main language's).
- The schema's own `form_languages`, which ckanext-fluent reads for fields without their own, count too.
- Applying a proposal to a multilingual field stored as JSON text keeps the field's other languages.
- A deleted dataset's proposal is no longer listed on the proposals page.
- The translation check in the form reads the source text in the source language, and the stored translation by language
  code as the rest does (`sv` finds `sv_SE`), so it does not call a translation outdated by mistake.

### Added

- `ckan ai-translation propose --public-only` leaves private datasets out, so their texts are not sent to the AI service. Each dataset
  is read again from the database just before the call, so one made private since the search is left out too.
## [0.1.5] - 2026-12-11

### Changed

- The installation example pins LiteLLM 1.113.2. ckanext-ai-connector 0.3.8 needs it, so with the old `litellm==1.102.1`
  pip quietly installed connector 0.3.7. No code change.

## [0.1.4] - 2026-12-03

### Changed

- `doctor` says how long ago the worker silent longest showed a sign of life, and that a worker
  counts as gone after more than 90 s of silence; one silent for more than 60 s is a note that it has probably stopped.
  A worker in a container that was just replaced was counted as listening without a word.

## [0.1.3] - 2026-12-02

### Changed

- The README and the example schema say that the example holds only the fields this extension needs: CKAN empties its
  own fields that the form does not send, so with the example as it is a dataset's licence, version, author and
  maintainer are lost at its first save in the form. The README no longer calls the configuration complete.
- The README gives the plugin order with ckanext-ai-metadata too, says that pip shows ckanext-fluent's commit
  `eb5581a` as 1.0.0, and where the install lines go in ckan-docker's `ckan/Dockerfile`.
- The README starts the worker in ckan-docker from a file in `ckan/docker-entrypoint.d/`, so it starts with every new
  container (also after a rebuild) and again if it stops; `docker compose exec` is left for a quick try.

## [0.1.2] - 2026-12-01

### Changed

- The README says, for CKAN's Docker images, to set a fixed `SECRET_KEY` in `.env` (else keys entered on the AI
  settings page can no longer be read after a rebuild) and to run `doctor` once the container is up. In ckan-docker the worker is started inside the CKAN container.
- The README gives one plugin order (`ai_translation fluent scheming_datasets`, as the example schema) and a complete
  configuration: ckanext-scheming 3.1.0, `scheming.dataset_schemas`, `scheming.presets` and the default language, also
  for CKAN's Docker images (in `ckan/Dockerfile`, as `ckan-sys`, with `envvars` last in `CKAN__PLUGINS`; with `envvars`
  earlier, ckanext-scheming loaded no schema, and nothing said why).
- The example schema has a landing page field (`url`), which ckanext-ai-metadata's setup check asks for.
- The README links a short video of the extension at the top.

### Fixed

- The worker command starts on CKAN 2.11 too: rq 1.16 there calls the worker's time to live `default_worker_ttl` and
  refused `worker_ttl` ("unexpected keyword argument"). The name is now taken from the installed rq.

## [0.1.1] - 2026-11-29

### Changed

- The README says that ckanext-ai-connector is a separate extension with its own plugin, installed with this one or
  kept if 0.3 is already installed, in the same words as ckanext-ai-metadata's README.

## [0.1.0] - 2026-11-29

The first release, split out of ckanext-metadata-assistant (now ckanext-ai-metadata), with its own consumer and
purpose in ckanext-ai-connector.

### Added

- **Settings from the dataset schema** (`ckanext.ai_translation.schema_file`, else scheming's schema; the block
  `ai_translation: {level, source}`), the rules `translation_missing` and `translation_outdated`, and the validators
  `ai_translation_state`, `ai_translation_fluent_from_core`, `ai_translation_fluent_to_core`,
  `ai_translation_fluent_tags_strip` and `ai_translation_fluent_tags_output`. The source text is the source language's
  box; CKAN's own field is the source only for the portal's language, or when the dataset has no multilingual field.
- **Language codes follow one rule** (`language_codes.py`): `pt-BR` is `pt_BR`; `sv_SE` finds `sv`, and `sv` its one
  regional variant; `pt_PT` and `pt_BR` stay two languages. Fluent's box for `pt-BR` is found for CKAN's `pt_BR`, and
  the API's `languages` takes either spelling.
- The command `ckan ai-translation migrate-multilingual`, the helper `ai_translation_languages`, and an example schema
  (`ckanext.ai_translation.examples:fluent_schema.yaml`).
- **Translation by AI, as suggestions only:** the action `ai_translation_translate_dataset` (editors of the dataset,
  signed-in only, also where anonymous visitors may create datasets), the instruction to the AI as the runtime option
  `ckanext.ai_translation.instructions`, and the sysadmin page `/ckan-admin/ai-translation` to edit it and try it on a
  dataset; the page says at the top which languages it translates from and into. The default instructions ask the AI
  to keep units of measure (an English mile is not a Swedish mil). A keyword the AI suggests holds only what CKAN saves
  in a tag.
- **A section of its own in the dataset form:** the translation findings for the form as it is (action
  `ai_translation_check`), "Get translations" with editable suggestions next to the source text that are put into the
  form, and an open proposal for the dataset. A suggestion's card shows what the language's box holds now, and whether
  using it replaces that text or adds to it. Fields and languages are named as the page names them, by the schema's
  label in the page's language.
- **Background jobs and limits:** `ai_translation_job_start`, `ai_translation_job_status`, the queue `ai_translation`,
  `ckan ai-translation worker`, and the options `ckanext.ai_translation.jobs`, `max_concurrent`, `max_per_minute`,
  `max_jobs_per_user`, `max_per_user_per_day`, `retry_pauses`, `breaker_failures`, `breaker_seconds` and
  `slot_wait_seconds`.
- **Proposals for the whole catalogue:** the table `ai_translation_proposal` (migration `ai_translation_001`, `ckan db
  upgrade -p ai_translation`), `ckan ai-translation propose`, the page `/ai-translation/proposals` where an editor
  compares, corrects and applies or rejects them (applied as the editor, one at a time without reloading the page),
  the sysadmin page `/ckan-admin/ai-translation/proposals`, a dashboard tab, and the setup check
  `ckan ai-translation doctor`.
- **More fields:** the AI can translate further multilingual text fields, turned on one at a time on the page
  `/ckan-admin/ai-translation/fields` (runtime option `ckanext.ai_translation.translate_fields`) or with
  `ai_translate: true` in the schema; at most 8, each text at most 5000 characters. A queued translation sends only the
  fields still turned on when it runs; a proposal is neither offered nor applied once a further field's source text has
  changed; a translation far longer than its source is left out.
- **The keywords in the page's language.** On a page in a target language, the dataset page's tag row and the
  multilingual keyword field's row (ckanext-fluent's `fluent_tags.html`; needs `ai_translation` before `fluent` in
  `ckan.plugins`) show that language's keywords, linked to a search on them, and a facet with them stands next to
  CKAN's tag facet. Each target language's keywords are indexed in `vocab_<field>_<language>`: rebuild the search index
  once after installing (`ckan search-index rebuild`). The helper `ai_translation_popular_keywords` gives a theme's
  start page the same.
- **The translated keywords in the DCAT export:** the profile `ai_translation_keywords` for ckanext-dcat adds each
  target language's keywords as `dcat:keyword` with their language tag, unless the dataset has `tags_translated`
  (which ckanext-dcat exports itself).
- The public module `ckanext/ai_translation/api.py`, version 1: `languages`, `source_language`, `findings`, `is_ready`.

'use strict';

// The translation part of the dataset form (assets/js/translation-form.js), without a browser. Run: node --test
const test = require('node:test');
const assert = require('node:assert/strict');
const form = require('../../assets/js/translation-form.js');

class Field extends EventTarget {
  constructor(name, value, extra = {}) {
    super();
    Object.assign(this, { name, value, type: 'text', disabled: false }, extra);
    this.events = [];
    this.addEventListener('input', () => this.events.push('input'));
    this.addEventListener('change', () => this.events.push('change'));
  }
}

function fakeForm(fields) {
  return {
    elements: fields,
    querySelector(selector) {
      const match = /^\[name="(.+)"\]$/.exec(selector);
      return fields.find((field) => match && field.name === match[1]) || null;
    },
  };
}

test('texts come from the page when given, and fall back to English', () => {
  assert.equal(form.t('queued_position', { count: 3 }), 'Waiting in line: 3 before you…');
  form.setStrings({ use: 'Använd', used: '' });
  assert.equal(form.t('use'), 'Använd');
  assert.equal(form.t('used'), 'Used');   // an empty translation keeps the English text
  form.setStrings({ use: 'Use' });
});

test('the draft has every input, the fluent inputs as they are, and the dataset id', () => {
  const draft = form.formDraft(fakeForm([
    new Field('_csrf_token', 'secret'), new Field('pkg_name', 'abc'), new Field('title_translated-sv', 'Badplatser'),
    new Field('title_translated-en', ''), new Field('tag_string', 'bad,vatten'),
    new Field('private', 'True', { type: 'checkbox', checked: false }), new Field('save', '', { type: 'submit' }),
  ]), 'd-1');
  assert.deepEqual(draft, { 'title_translated-sv': 'Badplatser', 'title_translated-en': '', tag_string: 'bad,vatten', id: 'd-1' });
});

test('a text area is read with CRLF line breaks, as the browser posts it', () => {
  const draft = form.formDraft(fakeForm([new Field('notes_translated-sv', 'a\nb\r\nc', { tagName: 'TEXTAREA' }),
                                         new Field('title', 'x\ny', { tagName: 'INPUT' })]));
  assert.equal(draft['notes_translated-sv'], 'a\r\nb\r\nc');
  assert.equal(draft.title, 'x\ny');
});

test('a suggestion goes into the input for its field and language', () => {
  const title = new Field('title_translated-en', 'Old');
  const keywords = new Field('keywords_translated-en', 'water, Bathing');
  const page = fakeForm([title, keywords]);
  assert.equal(form.applyTranslation(page, { target_field: 'title_translated', language: 'en', suggested_value: 'Bathing sites' }), true);
  assert.equal(title.value, 'Bathing sites');
  assert.deepEqual(title.events, ['input', 'change']);
  // Keywords are added to the ones there, without duplicates whatever the case.
  form.applyTranslation(page, { target_field: 'keywords_translated', language: 'en', suggested_value: ['bathing', 'beach'] });
  assert.equal(keywords.value, 'water, Bathing, beach');
  // No input for the language: nothing happens.
  assert.equal(form.applyTranslation(page, { target_field: 'title_translated', language: 'de', suggested_value: 'x' }), false);
});

test('the editor\'s text replaces the suggestion, and an empty one is refused', () => {
  const keywords = { field: 'tag_string', suggested_value: ['a', 'b'] };
  assert.deepEqual(form.withEditedText(keywords, ' c, , d ').suggested_value, ['c', 'd']);
  assert.equal(form.withEditedText({ suggested_value: 'Title' }, '  New  ').suggested_value, 'New');
  assert.equal(form.isBlank(form.withEditedText(keywords, ' , ')), true);
  assert.equal(form.isBlank({ suggested_value: '  ' }), true);
  assert.equal(form.isBlank({ suggested_value: 'x' }), false);
  assert.equal(form.asText(['a', 'b']), 'a, b');
  assert.equal(form.asText(null), '');
  assert.equal(form.capitalize('svenska'), 'Svenska');
});

test('the first error message is found whatever field it is under', () => {
  assert.equal(form.firstErrorMessage({ __type: 'Validation Error', ai: ['No model.'] }), 'No model.');
  assert.equal(form.firstErrorMessage({ message: 'Access denied' }), 'Access denied');
  assert.equal(form.firstErrorMessage(null), '');
});

function scripted(answers) {
  const calls = [];
  const post = (action, body) => {
    calls.push([action, body]);
    const next = answers.shift();
    return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
  };
  return { post, calls };
}
const noWait = () => Promise.resolve();

test('a queued job is followed until it is done, with progress', async () => {
  const { post, calls } = scripted([
    { success: true, result: { state: 'queued', job_id: 'j1', position: 2 } },
    { success: true, result: { state: 'running' } },
    { success: true, result: { state: 'done', result: { suggestions: [{ field: 'title' }] } } },
  ]);
  const progress = [];
  const outcome = await form.translate({ id: 'd-1' }, post, noWait, (job) => progress.push(form.progressText(job)));
  assert.deepEqual(outcome, { result: { suggestions: [{ field: 'title' }] } });
  assert.deepEqual(calls.map((call) => call[0]), ['ai_translation_job_start', 'ai_translation_job_status', 'ai_translation_job_status']);
  assert.deepEqual(calls[0][1], { dataset: { id: 'd-1' } });
  assert.deepEqual(calls[1][1], { job_id: 'j1' });
  assert.deepEqual(progress, ['Waiting in line: 2 before you…', 'AI is translating…']);
});

test('a job run at once needs no polling', async () => {
  const { post, calls } = scripted([{ success: true, result: { state: 'done', result: { suggestions: [] } } }]);
  assert.deepEqual(await form.translate({}, post, noWait), { result: { suggestions: [] } });
  assert.equal(calls.length, 1);
});

test('a refusal, a failed job, a lost connection and a timeout each end with a message', async () => {
  let run = scripted([{ success: false, error: { ai: ['The AI is not set up.'] } }]);
  assert.deepEqual(await form.translate({}, run.post, noWait), { error: 'The AI is not set up.' });

  run = scripted([{ success: true, result: { state: 'queued', job_id: 'j' } },
                  { success: true, result: { state: 'failed', error: 'Quota reached.' } }]);
  assert.deepEqual(await form.translate({}, run.post, noWait), { error: 'Quota reached.' });

  run = scripted([{ success: true, result: { state: 'queued', job_id: 'j' } },
                  new Error('net'), new Error('net'), new Error('net')]);
  assert.deepEqual(await form.translate({}, run.post, noWait), { error: 'The connection was lost. Try again.' });

  run = scripted([{ success: true, result: { state: 'queued', job_id: 'j' } }, new Error('net'),
                  { success: true, result: { state: 'done', result: { suggestions: [] } } }]);
  assert.deepEqual(await form.translate({}, run.post, noWait), { result: { suggestions: [] } });   // one loss is retried

  run = scripted([]);
  let clock = 0;
  const outcome = await form.followJob({ state: 'queued', job_id: 'j' }, run.post, noWait, null,
                                       { startedAt: 0, now: () => (clock += 7 * 60 * 1000) });
  assert.deepEqual(outcome, { error: 'The AI did not answer in time. Try again.' });
  assert.equal(run.calls.length, 0);
});

test('the suggestions name the field and languages as the page does, not as the job did', () => {
  // The job ran in a worker, which named them in the portal's main language (a browser test 2026-11-26).
  const suggestion = { field: 'title', label: 'Title', language: 'en', language_label: 'English',
                       source_language: 'sv', source_language_label: 'Swedish' };
  form.setPageNames({ fields: { title: 'Titel' }, languages: { en: 'engelska', sv: 'svenska' } });
  assert.deepEqual(form.namesOf(suggestion), { field: 'Titel', language: 'engelska', source: 'svenska' });
  form.setPageNames({});   // a page without the names: the job's own
  assert.deepEqual(form.namesOf(suggestion), { field: 'Title', language: 'English', source: 'Swedish' });
  assert.deepEqual(form.namesOf({ field: 'notes', language: 'en', source_language: 'sv' }),
                   { field: 'notes', language: 'en', source: 'sv' });
});

test('the keywords now in the form are shown as a list, and the card says the suggestion adds to them', () => {
  assert.equal(form.keywordList('GIS,NO2, geodata,,map '), 'GIS, NO2, geodata, map');
  assert.equal(form.keywordList(''), '');
  assert.match(form.STRINGS.current_added, /adds its keywords to these/);
});

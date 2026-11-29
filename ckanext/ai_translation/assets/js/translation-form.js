/* The translation part of the dataset form (templates/ai_translation/snippets/form_section.html).

   It shows the translation findings for the form as it is, asks the AI for translations of the form's texts (a background
   job: ai_translation_job_start, then ai_translation_job_status until it is done), and shows each suggestion next to its
   source text, editable. "Use" writes the text into the form's input for that field and language (ckanext-fluent:
   "title_translated-en"). Nothing is saved until the editor saves the dataset. */
(function () {
  'use strict';

  // Interface texts. English is the source; the template passes the page's language as JSON in data-i18n, with the same
  // keys (tests/test_i18n.py checks that the two lists match).
  var STRINGS = {
    findings_none: 'No translation is missing or out of date.',
    findings_failed: 'The translations could not be checked.',
    severity_error: 'Error',
    severity_warning: 'Needs review',
    severity_info: 'Information',
    running: 'AI is translating…',
    queued: 'Waiting for its turn with the AI…',
    queued_position: 'Waiting in line: {count} before you…',
    done: 'The suggestions are ready. Read each one before you use it.',
    nothing: 'There was nothing to translate.',
    failed: 'The translation could not be completed.',
    timeout: 'The AI did not answer in time. Try again.',
    lost: 'The connection was lost. Try again.',
    language_failed: 'No suggestions in {language}: {error}',
    heading_suggestions: 'Suggested translations',
    heading_proposal: 'Proposal from {date}',
    machine_note: 'Machine-translated: check each suggestion before you use it. Nothing is saved until you save the dataset.',
    source_label: '{language} (source)',
    current_replaced: 'Now in the form, replaced when you use the suggestion: {text}',
    current_added: 'Now in the form: {text}. Using the suggestion adds its keywords to these.',
    suggestion_label: 'Suggestion ({language}), you can edit it',
    field_language: '{field} ({language})',
    use: 'Use',
    used: 'Used',
    used_note: 'Added to the form. Save the dataset to keep it.',
    blank: 'The suggestion is empty. Write a text, or leave the field as it is.',
    field_missing: 'The form has no field for this translation.'
  };

  function t(key, params) {
    var text = STRINGS[key] || key;
    Object.keys(params || {}).forEach(function (name) {
      text = text.split('{' + name + '}').join(String(params[name]));
    });
    return text;
  }

  function setStrings(translations) {
    Object.keys(translations || {}).forEach(function (key) {
      if (translations[key]) STRINGS[key] = translations[key];
    });
  }

  // The form's values as the server reads a draft: one key per input, repeated names as a list. ckanext-fluent posts one
  // input per language ("title_translated-sv"), which the server understands as it is.
  function formDraft(form, datasetId) {
    var draft = {};
    function add(key, value) {
      if (key === '_csrf_token' || key === '_ckan_phase' || key === 'save' || key === 'pkg_name') return;
      if (Object.prototype.hasOwnProperty.call(draft, key)) {
        if (!Array.isArray(draft[key])) draft[key] = [draft[key]];
        draft[key].push(value);
      } else draft[key] = value;
    }
    Array.prototype.forEach.call(form.elements || [], function (field) {
      var key = field.name;
      if (!key || field.disabled || ['submit', 'button', 'file'].indexOf(field.type) !== -1) return;
      if ((field.type === 'checkbox' || field.type === 'radio') && !field.checked) return;
      if (field.multiple && field.options) {
        Array.prototype.forEach.call(field.options, function (option) { if (option.selected) add(key, option.value); });
        return;
      }
      // A browser posts a text area's line breaks as CRLF, and the saved texts have them so: the same here, so that the
      // check compares the form with the saved dataset as saving it will.
      add(key, String(field.tagName).toUpperCase() === 'TEXTAREA' ? crlf(field.value) : field.value);
    });
    if (datasetId) draft.id = datasetId;
    return draft;
  }

  function crlf(text) {
    return String(text || '').replace(/\r?\n/g, '\r\n');
  }

  // A suggestion as text for the edit box: keywords as "a, b".
  function asText(value) {
    return Array.isArray(value) ? value.join(', ') : String(value === undefined || value === null ? '' : value);
  }

  // A language's name begins a label: "svenska (källa)" -> "Svenska (källa)".
  function capitalize(text) {
    text = String(text || '');
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function splitKeywords(value) {
    return String(value || '').split(',').map(function (item) { return item.trim(); }).filter(Boolean);
  }

  // The suggestion with the editor's text in place of the AI's (keywords stay a list).
  function withEditedText(suggestion, text) {
    var edited = Object.assign({}, suggestion);
    edited.suggested_value = Array.isArray(suggestion.suggested_value) ? splitKeywords(text) : String(text || '').trim();
    return edited;
  }

  function isBlank(suggestion) {
    var value = suggestion.suggested_value;
    return Array.isArray(value) ? value.length === 0 : !String(value || '').trim();
  }

  // The form's input for a suggestion: its multilingual field and language, e.g. "title_translated-en".
  // ckanext-fluent writes a code pt-BR, CKAN pt_BR: either spelling (language_codes.py).
  function translationControl(form, suggestion) {
    var code = String(suggestion.language || '');
    var spellings = [code, code.replace(/_/g, '-'), code.replace(/-/g, '_')];
    for (var i = 0; i < spellings.length; i++) {
      var found = form.querySelector('[name="' + suggestion.target_field + '-' + spellings[i] + '"]');
      if (found) return found;
    }
    return null;
  }

  // Keywords are added to the ones in the input (no duplicates, whatever the case); a text replaces the input's.
  function mergedValue(current, suggested) {
    if (!Array.isArray(suggested)) return String(suggested || '');
    var seen = {};
    var merged = [];
    splitKeywords(current).concat(suggested.map(function (v) { return String(v).trim(); }).filter(Boolean))
      .forEach(function (keyword) {
        var key = keyword.toLowerCase();
        if (!seen[key]) { seen[key] = true; merged.push(keyword); }
      });
    return merged.join(', ');
  }

  function applyTranslation(form, suggestion) {
    var field = translationControl(form, suggestion);
    if (!field) return false;
    field.value = mergedValue(field.value, suggestion.suggested_value);
    if (typeof Event === 'function') {
      // The keywords' select2 re-renders from the input on change; the rest of the page listens for input.
      field.dispatchEvent(new Event('input', { bubbles: true }));
      field.dispatchEvent(new Event('change', { bubbles: true }));
    }
    return true;
  }

  // The first message of a CKAN error answer, whatever field it is filed under.
  function firstErrorMessage(error) {
    if (!error) return '';
    var keys = Object.keys(error);
    for (var i = 0; i < keys.length; i++) {
      if (keys[i].charAt(0) === '_' || keys[i] === 'message') continue;
      var value = [].concat(error[keys[i]])[0];
      if (typeof value === 'string' && value) return value;
    }
    return typeof error.message === 'string' ? error.message : '';
  }

  function progressText(job) {
    if (job && job.state === 'queued') return job.position ? t('queued_position', { count: job.position }) : t('queued');
    return t('running');
  }

  // Follow a job until it is done. ``post(action, body)`` returns a promise of the CKAN answer and ``wait(ms)`` a promise
  // that resolves after a while (both replaceable in tests). Resolves to {result} or {error}.
  var JOB_LIMIT_MS = 6 * 60 * 1000;

  function followJob(job, post, wait, onProgress, options) {
    options = options || {};
    var now = options.now || Date.now;
    var startedAt = options.startedAt !== undefined ? options.startedAt : now();
    var lost = 0;
    function step(current, delay) {
      if (current.state === 'done') return Promise.resolve({ result: current.result || {} });
      if (current.state === 'failed') return Promise.resolve({ error: current.error || t('failed') });
      if (onProgress) onProgress(current);
      if (now() - startedAt > JOB_LIMIT_MS) return Promise.resolve({ error: t('timeout') });
      return wait(delay).then(function () {
        return post('ai_translation_job_status', { job_id: job.job_id }).then(function (payload) {
          if (!payload || !payload.success) {
            return { error: firstErrorMessage(payload && payload.error) || t('lost') };
          }
          lost = 0;
          return step(payload.result, Math.min(delay + 500, 3000));
        }, function () {
          lost += 1;
          if (lost > 2) return { error: t('lost') };
          return step(current, delay);
        });
      });
    }
    return step(job, 1000);
  }

  // Start a translation of the draft and follow it.
  function translate(draft, post, wait, onProgress) {
    return post('ai_translation_job_start', { dataset: draft }).then(function (payload) {
      if (!payload || !payload.success) return { error: firstErrorMessage(payload && payload.error) || t('failed') };
      return followJob(payload.result, post, wait, onProgress);
    }, function () { return { error: t('lost') }; });
  }

  // --- drawing ---------------------------------------------------------------------------------------------------------

  function el(doc, tag, className, text) {
    var node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function renderFindings(container, findings) {
    var doc = container.ownerDocument;
    container.textContent = '';
    if (!findings || !findings.length) {
      container.appendChild(el(doc, 'p', 'ai-translation-form__ok', t('findings_none')));
      return;
    }
    var list = el(doc, 'ul', 'ai-translation-form__findings');
    findings.forEach(function (finding) {
      var item = el(doc, 'li', 'ai-translation-form__finding ai-translation-form__finding--' + finding.severity);
      item.setAttribute('data-code', finding.code);
      item.appendChild(el(doc, 'strong', '', t('severity_' + finding.severity) + ': '));
      item.appendChild(doc.createTextNode(finding.message));
      list.appendChild(item);
    });
    container.appendChild(list);
  }

  // The names of the field and the languages in the page's language (data-labels). The job may have run in a worker or
  // an API request, which names them in the portal's main language: a browser test 2026-11-26 found "Title (English)"
  // and "Swedish (källa)" on a Swedish page. The suggestion's own names are the fallback.
  var pageNames = { fields: {}, languages: {} };

  function setPageNames(names) {
    pageNames = { fields: (names && names.fields) || {}, languages: (names && names.languages) || {} };
  }

  // Keywords as the form keeps them ("GIS,NO2"), shown as a list (browser test 2026-11-27).
  function keywordList(text) {
    return String(text || '').split(',').map(function (word) { return word.trim(); }).filter(Boolean).join(', ');
  }

  function namesOf(suggestion) {
    return {
      field: pageNames.fields[suggestion.field] || suggestion.label || suggestion.field,
      language: pageNames.languages[suggestion.language] || suggestion.language_label || suggestion.language,
      source: pageNames.languages[suggestion.source_language] || suggestion.source_language_label ||
              suggestion.source_language
    };
  }

  function renderSuggestions(container, result, form, heading, onUsed) {
    var doc = container.ownerDocument;
    container.textContent = '';
    container.hidden = false;
    container.appendChild(el(doc, 'h4', 'ai-translation-form__heading', heading));
    container.appendChild(el(doc, 'p', 'ai-translation-form__note', t('machine_note')));
    (result.suggestions || []).forEach(function (suggestion, index) {
      var names = namesOf(suggestion);
      var language = names.language;
      var item = el(doc, 'div', 'ai-translation-form__suggestion');
      var title = el(doc, 'strong', 'ai-translation-form__field',
                     t('field_language', { field: names.field, language: language }));
      item.appendChild(title);
      var row = el(doc, 'div', 'ai-translation-form__compare');
      var source = el(doc, 'div', 'ai-translation-form__source');
      source.appendChild(el(doc, 'span', 'ai-translation-form__label',
                            t('source_label', { language: capitalize(names.source) })));
      source.appendChild(el(doc, 'div', 'ai-translation-form__text', asText(suggestion.source_value)));
      // What the language's box holds now (a browser test 2026-11-24: "Use" replaced a Swedish text without a word).
      var control = form && translationControl(form, suggestion);
      var now = control && String(control.value || '').trim();
      if (now && Array.isArray(suggestion.suggested_value)) now = keywordList(now);
      var current = now ? el(doc, 'small', 'ai-translation-form__current d-block text-muted',
        t(Array.isArray(suggestion.suggested_value) ? 'current_added' : 'current_replaced', { text: now })) : null;
      if (current) source.appendChild(current);
      var edit = el(doc, 'div', 'ai-translation-form__edit');
      var boxId = 'ai-translation-' + (container.id || 'set') + '-' + index;
      var label = el(doc, 'label', 'ai-translation-form__label', t('suggestion_label', { language: language }));
      label.setAttribute('for', boxId);
      var box = el(doc, 'textarea', 'form-control');
      box.id = boxId;
      box.rows = (suggestion.long || suggestion.field === 'notes') ? 6 : 2;
      box.value = asText(suggestion.suggested_value);
      edit.appendChild(label);
      edit.appendChild(box);
      row.appendChild(source);
      row.appendChild(edit);
      item.appendChild(row);
      var use = el(doc, 'button', 'btn btn-primary btn-sm', t('use'));
      use.type = 'button';
      use.setAttribute('aria-label', t('use') + ': ' + title.textContent);
      var note = el(doc, 'span', 'ai-translation-form__used', '');
      note.setAttribute('role', 'status');
      use.addEventListener('click', function () {
        var edited = withEditedText(suggestion, box.value);
        if (isBlank(edited)) { note.textContent = t('blank'); return; }
        if (!applyTranslation(form, edited)) { note.textContent = t('field_missing'); return; }
        use.disabled = true;
        if (current) current.hidden = true;   // what the box held is gone now
        use.textContent = t('used');
        use.setAttribute('aria-label', t('used') + ': ' + title.textContent);
        box.readOnly = true;
        note.textContent = t('used_note');
        item.classList.add('ai-translation-form__suggestion--used');
        if (onUsed) onUsed();
      });
      item.appendChild(use);
      item.appendChild(note);
      container.appendChild(item);
    });
    (result.failed || []).forEach(function (failure) {
      container.appendChild(el(doc, 'p', 'ai-translation-form__note', t('language_failed', {
        language: pageNames.languages[failure.language] || failure.language_label || failure.language,
        error: failure.error })));
    });
  }

  // --- the page ----------------------------------------------------------------------------------------------------------

  function parseJSON(text, fallback) {
    try { return text ? JSON.parse(text) : fallback; } catch (error) { return fallback; }
  }

  function initialize(section) {
    var form = section.closest('form');
    if (!form) return;
    setStrings(parseJSON(section.getAttribute('data-i18n'), {}));
    setPageNames(parseJSON(section.getAttribute('data-labels'), {}));
    var apiBase = section.getAttribute('data-api-base') || '/api/3/action/';
    var datasetId = section.getAttribute('data-dataset-id') || '';
    var sourceFields = parseJSON(section.getAttribute('data-source-fields'), []);
    var findingsBox = section.querySelector('[data-ai-translation-findings]');
    var status = section.querySelector('[data-ai-translation-status]');
    var results = section.querySelector('[data-ai-translation-results]');
    var proposalBox = section.querySelector('[data-ai-translation-proposal]');
    var button = section.querySelector('[data-ai-translation-start]');

    function post(action, body) {
      var headers = { 'Content-Type': 'application/json' };
      var csrf = form.querySelector('input[name="_csrf_token"]');
      if (csrf && csrf.value) headers['X-CSRFToken'] = csrf.value;
      return fetch(apiBase + action, { method: 'POST', credentials: 'same-origin', headers: headers,
                                       body: JSON.stringify(body) })
        .then(function (response) { return response.json(); });
    }
    function wait(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }

    var checkTimer = null;
    var checkNumber = 0;
    function recheck() {
      if (!findingsBox) return;
      clearTimeout(checkTimer);
      checkTimer = setTimeout(function () {
        var mine = ++checkNumber;
        post('ai_translation_check', { dataset: formDraft(form, datasetId) }).then(function (payload) {
          if (mine !== checkNumber) return;   // an answer to an older form
          if (payload && payload.success) renderFindings(findingsBox, payload.result.findings);
          else findingsBox.textContent = t('findings_failed');
        }, function () { if (mine === checkNumber) findingsBox.textContent = t('findings_failed'); });
      }, 600);
    }
    // The findings follow the texts and their translations: title, notes, tag_string, the further fields' sources
    // (data-source-fields) and any *_translated-*.
    function relevant(target) {
      var name = (target && target.name) || '';
      return /^(title|notes|tag_string)$/.test(name) || sourceFields.indexOf(name) !== -1 ||
        /_translated-[a-z]{2,3}([_-][A-Za-z0-9]{2,8})*$/.test(name);
    }
    form.addEventListener('change', function (event) { if (relevant(event.target)) recheck(); });

    if (proposalBox) {
      var proposal = parseJSON(proposalBox.getAttribute('data-proposal'), null);
      if (proposal && proposal.suggestions && proposal.suggestions.length) {
        var extra = proposalBox.querySelector('[data-ai-translation-proposal-link]');
        renderSuggestions(proposalBox, proposal, form, t('heading_proposal', { date: proposal.created }), recheck);
        if (extra) proposalBox.appendChild(extra);
      }
    }

    if (button) {
      button.addEventListener('click', function () {
        button.disabled = true;
        status.textContent = t('running');
        translate(formDraft(form, datasetId), post, wait, function (job) { status.textContent = progressText(job); })
          .then(function (outcome) {
            button.disabled = false;
            if (outcome.error) { status.textContent = outcome.error; return; }
            var result = outcome.result || {};
            if (!(result.suggestions || []).length && !(result.failed || []).length) {
              status.textContent = t('nothing');
              return;
            }
            status.textContent = t('done');
            renderSuggestions(results, result, form, t('heading_suggestions'), recheck);
          });
      });
    }
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('DOMContentLoaded', function () {
      document.querySelectorAll('[data-ai-translation-form]').forEach(initialize);
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
      STRINGS: STRINGS, t: t, setStrings: setStrings, capitalize: capitalize, formDraft: formDraft, asText: asText,
      withEditedText: withEditedText, isBlank: isBlank, mergedValue: mergedValue, applyTranslation: applyTranslation,
      firstErrorMessage: firstErrorMessage, progressText: progressText, followJob: followJob, translate: translate,
      renderFindings: renderFindings, setPageNames: setPageNames, namesOf: namesOf,
      keywordList: keywordList
    };
  }
}());

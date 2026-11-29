/* The translation proposals (templates/ai_translation/snippets/proposals_list.html). "Apply" and "Reject" on one
   proposal are sent without reloading the page, so the editor stays where they are: the answer is shown in that
   proposal's box, and a decided proposal shrinks to its title and answer, so the next one comes up. "Apply the ticked
   proposals" and a page without scripts use the plain form. */
(function () {
  'use strict';

  // Only one proposal's own buttons are sent this way.
  function isSingleDecision(button) {
    return !!button && (button.name === 'apply_one' || button.name === 'reject_one');
  }

  // The fields the server needs for one decision: the CSRF token, the page, the ticked boxes and that proposal's texts.
  function decisionBody(form, button) {
    var body = new FormData(form);
    body.append(button.name, button.value);
    return body;
  }

  function showAnswer(box, answer, failedText) {
    var status = box.querySelector('[data-proposal-status]');
    var errors = (answer && answer.errors) || [];
    var messages = (answer && answer.messages) || [];
    if (!answer) { errors = [failedText]; }
    status.className = 'alert mt-2 mb-0 py-2 ' + (errors.length ? 'alert-danger' : 'alert-success');
    status.textContent = errors.concat(messages).join(' ');
    if (answer && answer.done) {
      // Everything but the title and the answer goes, with its inputs, so "Apply the ticked proposals" does not send
      // this proposal again.
      Array.prototype.slice.call(box.children).forEach(function (child) {
        if (child !== status && child.tagName !== 'H2') { box.removeChild(child); }
      });
      box.setAttribute('data-decided', '');
    }
    if (status.focus) { status.focus(); }   // keyboard and screen reader users stay at the proposal
    return status;
  }

  function setButtons(box, disabled) {
    Array.prototype.forEach.call(box.querySelectorAll('button'), function (button) { button.disabled = disabled; });
  }

  function decide(form, button, fetchFn) {
    var box = button.closest('[data-proposal]');
    var failedText = form.getAttribute('data-failed-text') || 'Could not be saved. Try again.';
    var body = decisionBody(form, button);
    setButtons(box, true);   // also the other button: Apply then Reject before the answer would contradict itself
    return fetchFn(form.action, {
      method: 'POST', body: body, credentials: 'same-origin', headers: { 'Accept': 'application/json' }
    }).then(function (response) {
      return response.ok ? response.json() : null;
    }).catch(function () {
      return null;
    }).then(function (answer) {
      if (!(answer && answer.done)) { setButtons(box, false); }
      return showAnswer(box, answer, failedText);
    });
  }

  // A later page's link, after `decided` proposals left this page: the server lists from that many fewer, so no
  // proposal is skipped (they moved up when the ones before them were decided).
  function pagerHref(href, currentPage, decided) {
    var match = /[?&]page=(\d+)/.exec(href);
    if (!decided || !match || Number(match[1]) <= currentPage) { return href; }
    return href.replace(/([?&])shift=\d+&?/, '$1').replace(/[?&]$/, '') + '&shift=' + decided;
  }

  function attach(form) {
    var decided = 0;
    form.addEventListener('submit', function (event) {
      var button = event.submitter;
      if (!isSingleDecision(button) || !window.fetch) { return; }
      event.preventDefault();
      decide(form, button, window.fetch.bind(window)).then(function () {
        decided = form.querySelectorAll('[data-decided]').length;
      });
    });
    var pager = document.querySelector('[data-proposals-pager]');
    if (pager) {
      pager.addEventListener('click', function (event) {
        var link = event.target.closest('a[href]');
        if (link) { link.href = pagerHref(link.getAttribute('href'), Number(pager.getAttribute('data-page')), decided); }
      });
    }
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { isSingleDecision: isSingleDecision, decisionBody: decisionBody, showAnswer: showAnswer,
                       decide: decide, pagerHref: pagerHref };
  } else if (typeof document !== 'undefined') {
    document.addEventListener('DOMContentLoaded', function () {
      Array.prototype.forEach.call(document.querySelectorAll('form[data-proposals]'), attach);
    });
  }
}());

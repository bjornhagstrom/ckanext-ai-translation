'use strict';

// The proposals page's script (assets/js/proposals.js), without a browser. Run: node --test
const test = require('node:test');
const assert = require('node:assert/strict');
const proposals = require('../../assets/js/proposals.js');

class Node {
  constructor(tagName, extra = {}) {
    Object.assign(this, { tagName, children: [], attributes: {}, disabled: false, focused: false }, extra);
  }
  appendChild(child) { this.children.push(child); return child; }
  removeChild(child) { this.children = this.children.filter((c) => c !== child); return child; }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return name in this.attributes ? this.attributes[name] : null; }
  focus() { this.focused = true; }
  querySelector(selector) {
    return selector === '[data-proposal-status]' ? this.children.find((c) => 'data-proposal-status' in c.attributes) : null;
  }
  querySelectorAll() { return this.children.flatMap((child) => child.buttons || []); }
  closest() { return this.box; }
}

function card() {
  const box = new Node('SECTION');
  const buttons = [new Node('BUTTON', { name: 'apply_one', value: 'p1' }), new Node('BUTTON', { name: 'reject_one' })];
  buttons.forEach((b) => { b.box = box; });
  box.appendChild(new Node('H2'));
  box.appendChild(new Node('DIV', { className: 'row' }));
  box.appendChild(new Node('DIV', { className: 'd-flex', buttons }));
  box.appendChild(new Node('DIV', { attributes: { 'data-proposal-status': '' } }));
  return { box, buttons };
}

function form() {
  const f = new Node('FORM', { action: '/ai-translation/proposals/decide' });
  f.setAttribute('data-failed-text', 'Could not be saved.');
  return f;
}

global.FormData = class { constructor() { this.items = []; } append(k, v) { this.items.push([k, v]); } };

test('only one proposal\'s own buttons are sent without reloading', () => {
  assert.equal(proposals.isSingleDecision({ name: 'apply_one' }), true);
  assert.equal(proposals.isSingleDecision({ name: 'reject_one' }), true);
  assert.equal(proposals.isSingleDecision({ name: 'apply_ticked' }), false);
  assert.equal(proposals.isSingleDecision(undefined), false);
});

test('an error is shown in the proposal, which stays as it is, and gets the focus', () => {
  const { box } = card();
  const status = proposals.showAnswer(box, { done: false, messages: [], errors: ['Tick the box first.'] }, 'Failed');
  assert.equal(status.textContent, 'Tick the box first.');
  assert.match(status.className, /alert-danger/);
  assert.equal(box.children.length, 4);
  assert.equal(status.focused, true);
});

test('a decided proposal keeps only its title and answer, so its inputs leave the form', () => {
  const { box } = card();
  const status = proposals.showAnswer(box, { done: true, messages: ['1 translation applied.'], errors: [] }, 'Failed');
  assert.equal(status.textContent, '1 translation applied.');
  assert.match(status.className, /alert-success/);
  assert.deepEqual(box.children.map((c) => c.tagName), ['H2', 'DIV']);
  assert.equal(box.children[1], status);
});

test('the answer of the server is shown, and both buttons wait for it', async () => {
  const { box, buttons } = card();
  let during;
  const status = await proposals.decide(form(), buttons[0], () => {
    during = buttons.map((b) => b.disabled);
    return Promise.resolve({ ok: true, json: () => ({ done: false, messages: [], errors: ['Tick the box first.'] }) });
  });
  assert.deepEqual(during, [true, true]);
  assert.deepEqual(buttons.map((b) => b.disabled), [false, false]);
  assert.equal(status.textContent, 'Tick the box first.');
});

test('no answer (a lost connection or a server error) shows the page text for it', async () => {
  const { box, buttons } = card();
  let sent;
  const status = await proposals.decide(form(), buttons[0], (url, options) => {
    sent = { url, options };
    return Promise.reject(new Error('offline'));
  });
  assert.equal(sent.url, '/ai-translation/proposals/decide');
  assert.equal(sent.options.headers.Accept, 'application/json');
  assert.deepEqual(sent.options.body.items, [['apply_one', 'p1']]);
  assert.equal(status.textContent, 'Could not be saved.');
  assert.equal(box.children.length, 4);
});

test('after decisions, a later page starts that many earlier, so no proposal is skipped', () => {
  assert.equal(proposals.pagerHref('/ai-translation/proposals?page=2', 1, 3), '/ai-translation/proposals?page=2&shift=3');
  assert.equal(proposals.pagerHref('/ai-translation/proposals?page=2&shift=1', 1, 3),
    '/ai-translation/proposals?page=2&shift=3');
  assert.equal(proposals.pagerHref('/ai-translation/proposals?page=1', 2, 3), '/ai-translation/proposals?page=1');
  assert.equal(proposals.pagerHref('/ai-translation/proposals?page=3', 2, 0), '/ai-translation/proposals?page=3');
});

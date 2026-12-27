'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const {JSDOM} = require('jsdom');

const initial = {title: 'Cache', prompt: 'Sketch the cache', agent: 'Agent', status: 'open', messages: []};
const result = spawnSync('uv', ['run', 'python', '-c',
  'import json,sys; from pair_review.views import render_sketch; print(render_sketch(json.loads(sys.argv[1])))',
  JSON.stringify(initial)], {encoding: 'utf8'});
assert.equal(result.status, 0, result.stderr);

function setup(t) {
  const sent = [];
  const dom = new JSDOM(result.stdout, {
    runScripts: 'dangerously',
    beforeParse(window) {
      window.acquireVsCodeApi = () => ({
        postMessage: message => sent.push(JSON.parse(JSON.stringify(message)))
      });
    }
  });
  // Textarea selection emits a deferred select event in jsdom.
  t.after(async () => {
    await new Promise(resolve => setTimeout(resolve, 0));
    dom.window.close();
  });
  const window = dom.window;
  const get = id => window.document.getElementById(id);
  const input = (id, text) => {
    get(id).value = text;
    get(id).dispatchEvent(new window.Event('input'));
  };
  const receive = data => window.dispatchEvent(new window.MessageEvent('message', {data}));
  assert.deepEqual(sent.shift(), {type: 'ready'});
  return {get, input, receive, sent};
}

test('private draft survives a question and an incoming answer', t => {
  const {get, input, receive, sent} = setup(t);
  assert.ok(get('submit').disabled);
  input('code', 'class Cache(\n  get?');
  input('question', 'Which order?');
  get('ask').click();
  assert.deepEqual(sent.at(-1), {type: 'action', action: 'ask', body: 'Which order?'});
  const q = {id: '1', author: 'user', body: 'Which order?'};
  receive({type: 'state', action: 'ask', state: {...initial, messages: [q]}});
  assert.equal(get('question').value, '');
  input('question', 'Another question');
  get('code').focus();
  get('code').setSelectionRange(6, 11);
  const answer = {id: '2', author: 'agent', questionId: '1', body: '<b>Most recent</b>'};
  receive({type: 'state', state: {...initial, messages: [q, answer]}});
  assert.equal(get('code').value, 'class Cache(\n  get?');
  assert.equal(get('code').selectionStart, 6);
  assert.equal(get('question').value, 'Another question');
  assert.equal(get('messages').querySelector('.agent p').textContent, answer.body);
  get('attach').click();
  get('ask').click();
  assert.equal(sent.at(-1).code, 'Cache');
});

test('restored pseudocode submits once and remains editable after a failure', t => {
  const {get, receive, sent} = setup(t);
  receive({type: 'restore', draft: {code: 'def test('}});
  get('submit').click();
  get('submit').click();
  assert.deepEqual(sent, [{type: 'action', action: 'submit', code: 'def test('}]);
  receive({type: 'error', message: 'Write failed'});
  assert.equal(get('code').value, 'def test(');
  assert.equal(get('code').readOnly, false);
  get('submit').click();
  receive({type: 'state', action: 'submit', state: {...initial, status: 'submitted', sketch: 'def test('}});
  assert.ok(get('code').readOnly && get('composer').hidden);
  assert.equal(get('code').value, 'def test(');
});

test('cancel does not forward code or a pending question and is final', t => {
  const {get, input, receive, sent} = setup(t);
  input('code', 'draft');
  input('question', 'pending');
  get('cancel').click();
  assert.deepEqual(sent.at(-1), {type: 'action', action: 'cancel'});
  receive({type: 'state', action: 'cancel', state: {...initial, status: 'cancelled'}});
  assert.equal(get('code').value, '');
  assert.equal(get('question').value, '');
  assert.ok(get('code').readOnly && get('composer').hidden);
});

test('submit preserves an unsent question until sent or explicitly cleared', t => {
  const {get, input, sent} = setup(t);
  input('code', 'class A');
  input('question', 'Is this correct?');
  get('submit').click();
  assert.ok(get('submit').disabled);
  assert.match(get('hint').textContent, /Send or clear/);
  assert.equal(sent.filter(m => m.type === 'action').length, 0);
  input('question', '');
  assert.equal(get('submit').disabled, false);
});

test('one unreadable record cannot hide other sketches in the picker', async () => {
  const {registerSketches} = require('../vscode/sketch');
  const folder = {uri: {fsPath: '/workspace'}};
  const files = ['bad', 'good'].map(name => ({fsPath: '/workspace/.pair-review/sketches/' + name + '.json'}));
  let command, choices, warning;
  const vscode = {
    workspace: {
      createFileSystemWatcher: () => ({onDidCreate() {}}),
      findFiles: async () => files,
      getWorkspaceFolder: () => folder
    },
    window: {
      showQuickPick: async items => { choices = items; },
      showWarningMessage: message => { warning = message; },
      showErrorMessage: assert.fail
    },
    commands: {registerCommand(name, handler) { command = handler; }}
  };
  registerSketches(vscode, {subscriptions: []}, () => ({
    async request(method, {id}) {
      if (id === 'bad') throw new Error('Unknown topic');
      return {title: 'Working sketch', status: 'open', createdAt: '2026-12-26'};
    }
  }));
  await command();
  assert.equal(choices.length, 1);
  assert.equal(choices[0].uri, files[1]);
  assert.match(warning, /1 unreadable/);
});

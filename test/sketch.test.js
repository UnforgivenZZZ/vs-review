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

function setup(t, context = {}) {
  const sent = [];
  const html = result.stdout.replace(/const initial=.*?;/, () => 'const initial=' + JSON.stringify({...initial, ...context}) + ';');
  const dom = new JSDOM(html, {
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

test('annotated source opens in place and navigation follows markers after edits', t => {
  const marks = [
    {startLine: 1, endLine: 1, marker: '# BEGIN SKETCH 1', hint: 'Design class'},
    {startLine: 3, endLine: 4, marker: '  # BEGIN SKETCH 2', hint: 'Add behavior'}
  ];
  const template = '# BEGIN SKETCH 1\nclass A:\n# END SKETCH 1\n\n  # BEGIN SKETCH 2\n  def get(self):\n    pass\n  # END SKETCH 2';
  const {get, input, receive, sent} = setup(t, {marks, template, target: 'cache.py'});
  receive({type: 'restore'});
  assert.equal(get('code').value, template);
  assert.equal(get('code').selectionStart, template.indexOf('class A'));
  assert.equal(get('submit').disabled, true);
  const [first, second] = get('sources').children;
  assert.equal(first.textContent, 'L1');
  assert.equal(second.textContent, 'L3–4');
  const changed = template.replace('class A:', 'class A:\n  enabled = True');
  input('code', changed);
  second.click();
  assert.equal(get('task').textContent, 'Add behavior');
  assert.equal(get('code').selectionStart, changed.indexOf('def get'));
  assert.equal(get('submit').disabled, false);
  assert.ok(!sent.some(m => m.type === 'source'));
  get('submit').click();
  assert.equal(sent.at(-1).code, changed);
});

test('restored drafts take priority over a generated snapshot, including a cleared draft', t => {
  const {get, receive} = setup(t, {template: 'initial source'});
  receive({type: 'restore', draft: {code: '', body: 'pending question'}});
  assert.equal(get('code').value, '');
  assert.equal(get('question').value, 'pending question');
});

test('live syntax preserves selection and ignores stale or lossy token responses', async t => {
  const {get, input, receive, sent} = setup(t, {language: 'python'});
  const text = 'class A <img>';
  input('code', text);
  await new Promise(resolve => setTimeout(resolve, 85));
  const revision = sent.at(-1).revision;
  assert.equal(sent.at(-1).type, 'syntax');
  get('code').setSelectionRange(6, 7);
  receive({type: 'syntax', revision, language: 'Python', tokens: [['hljs-keyword', 'class'], [null, ' A <img>']]});
  assert.equal(get('language').textContent, 'Python');
  assert.equal(get('syntax').querySelector('.hljs-keyword').textContent, 'class');
  assert.equal(get('syntax').querySelector('img'), null);
  assert.equal(get('code').selectionStart, 6);
  assert.equal(get('code').selectionEnd, 7);
  for (const value of ['class B <img>', 'class', 'my class', 'class', 'class A', 'class A:']) {
    input('code', value);
    assert.equal(get('syntax').textContent, value);
  }
  receive({type: 'syntax', revision, language: 'Rust', tokens: [['hljs-keyword', 'class A:']]});
  assert.equal(get('language').textContent, 'Python');
  await new Promise(resolve => setTimeout(resolve, 85));
  receive({type: 'syntax', revision: sent.at(-1).revision, language: 'Python', tokens: [[null, 'changed']]});
  assert.equal(get('syntax').textContent, 'class A:');
  assert.equal(get('code').value, 'class A:');
});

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
      isTrusted: true,
      createFileSystemWatcher: () => ({onDidCreate() {}}),
      findFiles: async () => files,
      getWorkspaceFolder: () => folder
    },
    window: {
      registerCustomEditorProvider() {},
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
  assert.equal(choices[0].id, 'good');
  assert.match(warning, /1 unreadable/);
});
test('custom editors keep drafts, languages and discussion actions scoped to their file', async () => {
  const {registerSketches} = require('../vscode/sketch');
  let provider;
  const storage = new Map(), requests = [];
  const folder = {uri: {fsPath: '/workspace'}};
  const vscode = {
    RelativePattern: class {},
    workspace: {
      isTrusted: true, getWorkspaceFolder: () => folder,
      createFileSystemWatcher: () => ({onDidCreate() {}, onDidChange() {}, dispose() {}})
    },
    window: {
      showErrorMessage: assert.fail,
      registerCustomEditorProvider(type, implementation) { provider = implementation; }
    },
    commands: {registerCommand() {}}
  };
  const bridge = {async request(method, params) {
    requests.push({method, ...params});
    if (method === 'loadSketch') return {title: 'Task', target: params.id, filename: params.id + '.sketch'};
    if (method === 'sketchSyntax') return {tokens: []};
    return {status: params.action === 'cancel' ? 'cancelled' : 'open'};
  }};
  const workspaceState = {get: key => storage.get(key), update: async (key, value) => storage.set(key, value)};
  registerSketches(vscode, {subscriptions: [], workspaceState}, () => bridge);
  async function open(id) {
    let receive;
    const uri = {fsPath: '/workspace/.pair-review/sketches/' + id + '/' + id + '.sketch',
      toString() { return this.fsPath; }};
    const received = [];
    const panel = {
      onDidChangeViewState() {}, onDidDispose() {},
      webview: {onDidReceiveMessage(fn) { receive = fn; }, postMessage(m) { received.push(m); }}
    };
    await provider.resolveCustomEditor({uri}, panel);
    await receive({type: 'ready'});
    return {receive, received};
  }
  const a = await open('cache.py'), b = await open('ui.tsx');
  await a.receive({type: 'draft', body: 'A?', code: 'draft A'});
  await b.receive({type: 'draft', body: 'B?', code: 'draft B'});
  await a.receive({type: 'action', action: 'ask', body: 'hello', id: 'ui.tsx'});
  assert.equal(requests.at(-1).id, 'cache.py');
  assert.equal(b.received.length, 2);
  await b.receive({type: 'syntax', code: 'abc'});
  assert.equal(requests.at(-1).filename, 'ui.tsx');
  await a.receive({type: 'action', action: 'cancel'});
  assert.equal((await open('cache.py')).received[0].draft, undefined);
  assert.deepEqual((await open('ui.tsx')).received[0].draft, {body: 'B?', code: 'draft B'});
});

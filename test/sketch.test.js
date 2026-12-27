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

test('source links jump by index and changing language keeps the draft intact', async t => {
  const sources = [
    {path: 'src/cache.py', startLine: 3, endLine: 4},
    {path: 'db/cache.sql', startLine: 2, endLine: 2}
  ];
  const {get, input, receive, sent} = setup(t, {sources});
  assert.equal(get('sources').hidden, false);
  const [python, sql] = get('sources').children;
  assert.equal(python.textContent, 'src/cache.py:3–4');
  assert.equal(sql.textContent, 'db/cache.sql:2');
  input('code', 'class A');
  sql.click();
  assert.deepEqual(sent.at(-1), {type: 'source', index: 1});
  receive({type: 'location', index: 1});
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(sql.getAttribute('aria-pressed'), 'true');
  assert.equal(sent.at(-1).type, 'syntax');
  assert.equal(sent.at(-1).code, 'class A');
  assert.equal(get('code').value, 'class A');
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

test('VS Code language drives the local lexer unless explicitly overridden', async () => {
  const {registerSketches} = require('../vscode/sketch');
  for (const override of [null, 'rust']) {
    let onCreate, receive;
    const opened = [], requests = [];
    const folder = {uri: {fsPath: '/workspace'}};
    const panel = {
      viewColumn: 1,
      onDidChangeViewState() {}, onDidDispose() {},
      webview: {onDidReceiveMessage(fn) { receive = fn; }, postMessage() {}}
    };
    const vscode = {
      ViewColumn: {Active: -1}, TextEditorRevealType: {InCenter: 0},
      Uri: {joinPath: (root, file) => root.fsPath + '/' + file},
      Range: class { constructor(start, end) { this.start = start; this.end = end; } },
      RelativePattern: class {},
      workspace: {
        isTrusted: true, getWorkspaceFolder: () => folder,
        getConfiguration: () => ({get: () => true}),
        createFileSystemWatcher: () => ({
          onDidCreate(fn) { onCreate ??= fn; }, onDidChange() {}, dispose() {}
        }),
        openTextDocument: async uri => ({
          uri, languageId: uri.endsWith('py') ? 'python' : 'typescriptreact', lineCount: 20,
          lineAt: line => ({range: {start: line, end: line}})
        })
      },
      window: {
        showErrorMessage: assert.fail,
        createWebviewPanel: () => panel,
        showTextDocument: async (doc, options) => {
          opened.push([doc.uri, options.selection.start, options.selection.end, options.viewColumn]);
          return {revealRange() {}};
        }
      },
      commands: {registerCommand() {}}
    };
    const sources = [
      {path: 'a.py', startLine: 3, endLine: 5},
      {path: 'b.tsx', startLine: 10, endLine: 10},
      {path: 'a.py', startLine: 15, endLine: 16}
    ];
    const bridge = {async request(method, params) {
      if (method === 'loadSketch') return {sources, title: 'Test', language: override, topic: 'test', html: ''};
      if (method === 'sketchState') return {status: 'open'};
      if (method === 'sketchSyntax') { requests.push(params); return {tokens: []}; }
      assert.equal(method, 'sketchSource');
    }};
    registerSketches(vscode, {subscriptions: [], workspaceState: {get() {}}}, () => bridge);
    await onCreate({fsPath: '/workspace/.pair-review/sketches/id.json'});
    await receive({type: 'ready'});
    assert.deepEqual(opened, [['/workspace/b.tsx', 9, 9, 2], ['/workspace/a.py', 2, 4, 2]]);
    await receive({type: 'syntax', code: 'test'});
    assert.equal(requests[0].language, override || 'python');
    await receive({type: 'source', index: 1, path: 'ignored.py'});
    await receive({type: 'syntax', code: 'test'});
    assert.equal(requests[1].language, override || 'typescriptreact');
    assert.equal(requests[1].filename, 'b.tsx');
    await receive({type: 'source', index: 2});
    assert.deepEqual(opened.at(-1), ['/workspace/a.py', 14, 15, 2]);
    await receive({type: 'source', index: 3});
    assert.equal(opened.length, 4);
  }
});

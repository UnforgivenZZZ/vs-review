'use strict';
const vscode = acquireVsCodeApi();
const byId = id => document.getElementById(id);
const code = byId('code'), question = byId('question'), attach = byId('attach');
const messages = byId('messages');
const syntax = byId('syntax');
const marks = initial.marks || [];
const template = initial.template || '';
code.value = template;
let edited = false;
let state = initial;
let busy = false;
let attached = '';
let historyKey;
let revision = 0, timer, lastCode;

byId('language').textContent = initial.language || 'Plain text';
byId('sources').hidden = !marks.length;
marks.forEach(({startLine, endLine, hint}, index) => {
  const button = document.createElement('button');
  button.textContent = 'L' + startLine + (endLine === startLine ? '' : '–' + endLine);
  button.title = hint;
  button.addEventListener('click', () => jump(index));
  byId('sources').append(button);
});

function jump(index) {
  const mark = marks[index];
  if (!mark || state.status === 'cancelled') return;
  const offset = code.value.indexOf(mark.marker);
  if (offset < 0) {
    byId('error').textContent = 'This marker was edited or removed. Your draft is still here.';
    return;
  }
  byId('error').textContent = '';
  const row = code.value.slice(0, offset).split('\n').length;
  const start = offset + mark.marker.length + 1;
  const indent = code.value.slice(start).match(/^[ \t]*/)[0].length;
  code.focus({preventScroll: true});
  code.setSelectionRange(start + indent, start + indent);
  code.scrollTop = Math.max(0, row - 5) * (parseFloat(getComputedStyle(code).lineHeight) || 22);
  code.scrollLeft = 0;
  syncScroll();
  Array.from(byId('sources').children).forEach((button, i) => {
    button.setAttribute('aria-pressed', String(i === index));
  });
  byId('task').textContent = mark.hint;
}

function syncScroll() {
  byId('numbers').scrollTop = code.scrollTop;
  syntax.scrollTop = code.scrollTop;
  syntax.scrollLeft = code.scrollLeft;
}

// Keep unaffected tokens colored during the round trip to the local lexer.
function mirrorEdit(text) {
  let first = syntax.firstChild, last = syntax.lastChild;
  let start = 0, end = text.length;
  while (first && text.startsWith(first.textContent, start)) {
    start += first.textContent.length;
    first = first.nextSibling;
  }
  const before = first ? first.previousSibling : last;
  while (last !== before && end - last.textContent.length >= start && text.endsWith(last.textContent, end)) {
    end -= last.textContent.length;
    last = last.previousSibling;
  }
  const stop = last ? last.nextSibling : syntax.firstChild;
  while (first !== stop) {
    const next = first.nextSibling;
    first.remove();
    first = next;
  }
  if (start < end) syntax.insertBefore(document.createTextNode(text.slice(start, end)), stop);
  syncScroll();
}

function requestSyntax(force = false) {
  if (!force && lastCode === code.value) return;
  lastCode = code.value;
  revision++;
  clearTimeout(timer);
  if (!force && lastCode && code.classList.contains('colored')) mirrorEdit(lastCode);
  else {
    code.classList.remove('colored');
    syntax.replaceChildren();
  }
  if (!initial.language && !initial.target && !initial.sources?.length) return;
  timer = setTimeout(() => {
    vscode.postMessage({type: 'syntax', revision, code: code.value});
  }, force ? 0 : 60);
}

function showSyntax(data) {
  if (data.revision !== revision) return;
  byId('language').textContent = data.language;
  if (!data.tokens.length) return;
  const fragment = document.createDocumentFragment();
  for (const [kind, value] of data.tokens) {
    if (!kind) fragment.append(value);
    else {
      const span = document.createElement('span');
      span.className = kind;
      if (kind === 'hljs-comment' && /(?:BEGIN|END) SKETCH [0-9]+/.test(value)) span.classList.add('marker');
      span.textContent = value;
      fragment.append(span);
    }
  }
  // Keep the textarea authoritative even if a lexer normalizes incomplete input.
  if (fragment.textContent !== code.value) return;
  syntax.replaceChildren(fragment);
  code.classList.add('colored');
  syncScroll();
}

function persist() {
  if (state.status === 'open') {
    vscode.postMessage({type: 'draft', code: code.value, body: question.value});
  }
}

function updateControls() {
  const open = state.status === 'open';
  code.readOnly = !open || busy;
  question.disabled = busy;
  byId('composer').hidden = !open;
  byId('cancel').parentElement.hidden = !open;
  const pendingQuestion = Boolean(question.value.trim());
  byId('submit').disabled = busy || !code.value.trim() || code.value === template || pendingQuestion;
  byId('sources').hidden = !marks.length || state.status === 'cancelled';
  if (open) {
    byId('hint').textContent = pendingQuestion
      ? 'Send or clear the question before submitting your sketch.'
      : marks.length ? 'Edit between the comments. Submit shares only this file’s sketch.'
      : 'Submit shares this sketch and starts work on this module. Cancel stops here.';
  }
  byId('cancel').disabled = busy;
  byId('ask').disabled = busy || !question.value.trim();
  attach.disabled = busy || !code.value.trim();
  byId('scope').textContent = attach.checked ? 'Code attached' :
    code.selectionStart !== code.selectionEnd ? 'Include selection' : 'Include sketch';
}

function updateLines() {
  requestSyntax();
  const n = code.value.split('\n').length;
  byId('count').textContent = n === 1 ? '1 line' : n + ' lines';
  byId('numbers').textContent = Array.from({length: n}, (_, i) => i + 1).join('\n');
  byId('numbers').scrollTop = code.scrollTop;
}

function renderMessages() {
  const key = state.messages.map(m => m.id).join(',');
  if (key === historyKey) return;
  historyKey = key;
  const atBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 40;
  messages.replaceChildren();
  if (!state.messages.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = 'Questions and replies appear here. Sending a question keeps your sketch open.';
    messages.append(empty);
    return;
  }
  const questions = state.messages.filter(m => m.author === 'user');
  for (const m of state.messages) {
    const item = document.createElement('article');
    const label = document.createElement('b');
    const index = questions.findIndex(q => q.id === (m.questionId || m.id)) + 1;
    item.className = m.author;
    label.textContent = m.author === 'user' ? 'You · Q' + index : state.agent + ' · Reply to Q' + index;
    const body = document.createElement('p');
    body.textContent = m.body;
    item.append(label, body);
    if (m.quotedCode) {
      const quote = document.createElement('pre');
      quote.textContent = m.quotedCode;
      item.append(quote);
    }
    messages.append(item);
  }
  if (atBottom) messages.scrollTop = messages.scrollHeight;
}

function render() {
  byId('status').textContent = state.status;
  byId('hint').textContent = {
    submitted: 'Sent to the agent. This sketch stays here for reference.',
    cancelled: 'Cancelled. This file will stay unchanged.'
  }[state.status];
  if (state.status === 'cancelled') byId('task').textContent = '';
  if (state.status !== 'open') {
    if (code.value !== (state.sketch || '')) code.value = state.sketch || '';
    question.value = '';
    attached = '';
  }
  renderMessages();
  updateLines();
  updateControls();
}

function send(action) {
  if (busy || state.status !== 'open') return;
  const message = {type: 'action', action};
  if (action === 'ask') {
    message.body = question.value;
    if (attached) message.code = attached;
  }
  if (action === 'submit') message.code = code.value;
  byId('error').textContent = '';
  busy = true;
  updateControls();
  vscode.postMessage(message);
}

code.addEventListener('scroll', syncScroll);
code.addEventListener('select', updateControls);
code.addEventListener('blur', updateControls);
code.addEventListener('input', () => {
  edited = true;
  attach.checked = false;
  attached = '';
  updateLines();
  updateControls();
  persist();
});
code.addEventListener('keydown', event => {
  if (code.readOnly || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.key === 'Escape') { byId('cancel').focus(); return; }
  const indent = code.value.slice(0, code.selectionStart).split('\n').pop().match(/^\s*/)[0];
  let insert;
  if (event.key === 'Tab' && !event.shiftKey) insert = '    ';
  else if (event.key === 'Enter' && indent) insert = '\n' + indent;
  else return;
  event.preventDefault();
  code.setRangeText(insert, code.selectionStart, code.selectionEnd, 'end');
  code.dispatchEvent(new Event('input'));
});
question.addEventListener('input', () => { updateControls(); persist(); });
attach.addEventListener('change', () => {
  attached = attach.checked ? code.value.slice(code.selectionStart, code.selectionEnd) || code.value : '';
  updateControls();
});
for (const action of ['ask', 'submit', 'cancel']) byId(action).addEventListener('click', () => send(action));
window.addEventListener('message', ({data}) => {
  if (data.type === 'syntax') return showSyntax(data);
  if (data.type === 'restore' && state.status === 'open') {
    if (!edited && typeof data.draft?.code === 'string') code.value = data.draft.code;
    if (!question.value) question.value = data.draft?.body || '';
    if (!edited && marks.length) jump(0);
  } else if (data.type === 'state') {
    state = data.state;
    if (data.action) busy = false;
    if (data.action === 'ask') {
      question.value = '';
      attach.checked = false;
      attached = '';
      persist();
    }
  } else if (data.type === 'error') {
    busy = false;
    byId('error').textContent = data.message;
  }
  render();
});
render();
if (marks.length && state.status === 'submitted') jump(0);
vscode.postMessage({type: 'ready'});

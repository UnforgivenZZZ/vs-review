'use strict';
const vscode = acquireVsCodeApi();
const byId = id => document.getElementById(id);
const code = byId('code'), question = byId('question'), attach = byId('attach');
const messages = byId('messages');
let state = initial;
let busy = false;
let attached = '';
let historyKey;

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
  byId('submit').disabled = busy || !code.value.trim() || pendingQuestion;
  if (open) {
    byId('hint').textContent = pendingQuestion
      ? 'Send or clear the question before submitting your sketch.'
      : 'Submit shares this sketch and starts work on this module. Cancel stops here.';
  }
  byId('cancel').disabled = busy;
  byId('ask').disabled = busy || !question.value.trim();
  attach.disabled = busy || !code.value.trim();
  byId('scope').textContent = attach.checked ? 'Code attached' :
    code.selectionStart !== code.selectionEnd ? 'Include selection' : 'Include sketch';
}

function updateLines() {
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
    cancelled: 'Cancelled. No implementation was requested for this module.'
  }[state.status];
  if (state.status !== 'open') {
    code.value = state.sketch || '';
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

code.addEventListener('scroll', () => { byId('numbers').scrollTop = code.scrollTop; });
code.addEventListener('select', updateControls);
code.addEventListener('blur', updateControls);
code.addEventListener('input', () => {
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
  if (data.type === 'restore' && data.draft && state.status === 'open') {
    if (!code.value) code.value = data.draft.code || '';
    if (!question.value) question.value = data.draft.body || '';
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
vscode.postMessage({type: 'ready'});

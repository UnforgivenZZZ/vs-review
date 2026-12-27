'use strict';
const path = require('node:path');

// Keep the source group beside the sketch and leave keyboard focus in the sketch.
async function showSource(vscode, folder, panel, bridge, source) {
  await bridge.request('sketchSource', {path: source.path});
  const uri = vscode.Uri.joinPath(folder.uri, ...source.path.split('/'));
  const document = await vscode.workspace.openTextDocument(uri);
  const start = Math.min(source.startLine, document.lineCount) - 1;
  const end = Math.min(source.endLine, document.lineCount) - 1;
  const selection = new vscode.Range(document.lineAt(start).range.start, document.lineAt(end).range.end);
  const editor = await vscode.window.showTextDocument(document, {
    viewColumn: panel.viewColumn ? panel.viewColumn + 1 : vscode.ViewColumn.Beside,
    preview: false, preserveFocus: true, selection
  });
  editor.revealRange(selection, vscode.TextEditorRevealType.InCenter);
  if (source.endLine > document.lineCount) {
    vscode.window.showWarningMessage(`Pair Sketch: ${source.path} is now shorter. Showing the nearest available lines.`);
  }
  return document.languageId;
}

function registerSketches(vscode, context, bridgeFor) {
  const pattern = '**/.pair-review/sketches/*.json';
  const panels = new Map();
  const showError = error => vscode.window.showErrorMessage(`Pair Sketch: ${error.message}`);

  async function open(uri) {
    const folder = vscode.workspace.getWorkspaceFolder(uri);
    const root = folder?.uri.fsPath;
    if (!vscode.workspace.isTrusted || !root ||
        path.dirname(uri.fsPath) !== path.join(root, '.pair-review', 'sketches')) {
      throw new Error('Open the sketch’s project root as a trusted workspace folder.');
    }
    const id = path.basename(uri.fsPath, '.json');
    const key = 'pairSketch.' + uri.toString();
    if (panels.has(key)) return panels.get(key).reveal();
    const bridge = bridgeFor(root);
    const initial = await bridge.request('loadSketch', {id});
    if (panels.has(key)) return panels.get(key).reveal();
    const panel = vscode.window.createWebviewPanel(
      'pairReview.sketch', 'Sketch: ' + initial.title, vscode.ViewColumn.Active,
      {enableScripts: true, localResourceRoots: [], retainContextWhenHidden: true}
    );
    panels.set(key, panel);
    let disposed = false;
    let closed = false;
    const post = message => !disposed && panel.webview.postMessage(message);
    const error = err => post({type: 'error', message: err.message});
    const sources = initial.sources || [];
    let syntax = {language: initial.language, filename: sources[0]?.path || ''};
    const jump = async index => {
      const source = sources[index];
      const detected = await showSource(vscode, folder, panel, bridge, source);
      syntax = {
        language: initial.language || (detected === 'plaintext' ? null : detected),
        filename: source.path
      };
      post({type: 'location', index});
    };
    const openSources = async () => {
      // Open each file once, with the primary location visible on top.
      const files = new Map();
      sources.forEach((source, i) => {
        if (!files.has(source.path)) files.set(source.path, i);
      });
      for (const index of [...files.values()].reverse()) {
        if (disposed) break;
        try { await jump(index); } catch (err) { showError(err); }
      }
    };
    const update = (state, action) => {
      if (state.status !== 'open') {
        closed = true;
        context.workspaceState.update(key, undefined).then(undefined, showError);
      }
      post({type: 'state', state, action});
    };
    const refresh = async () => {
      try {
        update(await bridge.request('sketchState', {id}));
      } catch (err) { error(err); }
    };
    const watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(
      folder, `.pair-review/{sketches/${id}/*.json,topics/${initial.topic}.jsonl}`
    ));
    watcher.onDidCreate(refresh);
    watcher.onDidChange(refresh);
    panel.onDidChangeViewState(() => { if (panel.visible) refresh(); });
    panel.webview.onDidReceiveMessage(async message => {
      try {
        if (message.type === 'ready') {
          post({type: 'restore', draft: context.workspaceState.get(key)});
          await openSources();
          await refresh();
        } else if (message.type === 'source' && Number.isInteger(message.index) && sources[message.index]) {
          await jump(message.index);
        } else if (message.type === 'syntax') {
          const result = await bridge.request('sketchSyntax', {...syntax, code: message.code});
          post({type: 'syntax', revision: message.revision, ...result});
        } else if (message.type === 'draft' && !closed) {
          // Unsent edits stay in VS Code workspace storage.
          await context.workspaceState.update(key, {code: message.code, body: message.body});
        } else if (message.type === 'action') {
          const {action, body, code} = message;
          const state = await bridge.request('sketchAction', {id, action, body, code});
          update(state, action);
        }
      } catch (err) { error(err); }
    });
    panel.onDidDispose(() => {
      disposed = true;
      watcher.dispose();
      panels.delete(key);
    });
    panel.webview.html = initial.html;
  }

  const requests = vscode.workspace.createFileSystemWatcher(pattern);
  context.subscriptions.push(requests, requests.onDidCreate(async uri => {
    if (!vscode.workspace.isTrusted) return;
    try {
      if (vscode.workspace.getConfiguration('pairReview').get('autoOpen', true) ||
          await vscode.window.showInformationMessage('Your agent requested a code sketch.', 'Open sketch')) {
        await open(uri);
      }
    } catch (err) { showError(err); }
  }));
  context.subscriptions.push(vscode.commands.registerCommand('pairReview.openSketch', async () => {
    try {
      const files = await vscode.workspace.findFiles(pattern, '**/node_modules/**', 500);
      const items = [];
      let skipped = 0;
      for (const uri of files) {
        const root = vscode.workspace.getWorkspaceFolder(uri)?.uri.fsPath;
        if (!root || path.dirname(uri.fsPath) !== path.join(root, '.pair-review', 'sketches')) continue;
        const id = path.basename(uri.fsPath, '.json');
        try {
          const summary = await bridgeFor(root).request('sketchSummary', {id});
          items.push({label: summary.title, description: summary.status, detail: summary.createdAt, uri});
        } catch {
          skipped++;
        }
      }
      if (skipped) {
        vscode.window.showWarningMessage(`Pair Sketch skipped ${skipped} unreadable record(s).`);
        if (!items.length) return;
      }
      if (!items.length) return vscode.window.showInformationMessage('No sketches yet. Ask your agent to start Pair Sketch.');
      items.sort((a, b) => b.detail.localeCompare(a.detail));
      const picked = await vscode.window.showQuickPick(items, {placeHolder: 'Choose a sketch'});
      if (picked) await open(picked.uri);
    } catch (err) { showError(err); }
  }));
}
module.exports = {registerSketches};

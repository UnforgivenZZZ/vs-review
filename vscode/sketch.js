'use strict';
const path = require('node:path');

function registerSketches(vscode, context, bridgeFor) {
  const pattern = '**/.pair-review/sketches/*.json';
  const legacyPanels = new Map();
  const showError = error => vscode.window.showErrorMessage(`Pair Sketch: ${error.message}`);

  function workspace(uri) {
    const folder = vscode.workspace.getWorkspaceFolder(uri);
    if (!folder || !vscode.workspace.isTrusted) throw new Error('Open a trusted project folder.');
    const root = folder.uri.fsPath;
    const directory = path.join(root, '.pair-review', 'sketches');
    const relative = path.relative(directory, uri.fsPath).split(path.sep);
    const custom = relative.length === 2 && relative[1].endsWith('.sketch');
    if (!custom && (relative.length !== 1 || !relative[0].endsWith('.json'))) {
      throw new Error('Open the sketch’s project root as a workspace folder.');
    }
    const id = custom ? relative[0] : path.basename(relative[0], '.json');
    return {folder, bridge: bridgeFor(root), id};
  }

  async function connect(uri, panel) {
    const {folder, bridge, id} = workspace(uri);
    const key = 'pairSketch.' + uri.toString();
    const initial = await bridge.request('loadSketch', {id});
    if (initial.filename && path.basename(uri.fsPath) !== initial.filename) {
      throw new Error('The sketch file does not match its request.');
    }
    panel.title = initial.target ? path.basename(initial.target) + '.sketch' : 'Sketch: ' + initial.title;
    panel.webview.options = {enableScripts: true, localResourceRoots: []};
    let disposed = false;
    let closed = false;
    const post = message => !disposed && panel.webview.postMessage(message);
    const error = err => post({type: 'error', message: err.message});
    const filename = initial.target || initial.sources?.[0]?.path || '';
    const update = (state, action) => {
      if (state.status !== 'open' && !closed) {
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
          await refresh();
        } else if (message.type === 'syntax') {
          const result = await bridge.request('sketchSyntax', {language: initial.language, filename, code: message.code});
          post({type: 'syntax', revision: message.revision, ...result});
        } else if (message.type === 'draft' && !closed) {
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
    });
    panel.webview.html = initial.html;
  }

  const provider = {
    async openCustomDocument(uri) { return {uri, dispose() {}}; },
    async resolveCustomEditor(document, panel) {
      try { await connect(document.uri, panel); } catch (err) { showError(err); }
    }
  };
  context.subscriptions.push(vscode.window.registerCustomEditorProvider('pairReview.sketch', provider, {
    supportsMultipleEditorsPerDocument: false, webviewOptions: {retainContextWhenHidden: true}
  }));

  async function open(folder, id, summary) {
    const dir = vscode.Uri.joinPath(folder.uri, '.pair-review', 'sketches');
    if (summary.filename) {
      const file = vscode.Uri.joinPath(dir, id, summary.filename);
      return vscode.commands.executeCommand('vscode.openWith', file, 'pairReview.sketch',
        {viewColumn: vscode.ViewColumn.Active, preview: false});
    }
    // Older requests have no annotated file. Keep their existing drafts accessible.
    const uri = vscode.Uri.joinPath(dir, id + '.json');
    const key = uri.toString();
    if (legacyPanels.has(key)) return legacyPanels.get(key).reveal();
    const panel = vscode.window.createWebviewPanel('pairReview.sketch', summary.title,
      vscode.ViewColumn.Active, {retainContextWhenHidden: true});
    legacyPanels.set(key, panel);
    panel.onDidDispose(() => legacyPanels.delete(key));
    await connect(uri, panel);
  }

  const requests = vscode.workspace.createFileSystemWatcher(pattern);
  context.subscriptions.push(requests, requests.onDidCreate(async uri => {
    if (!vscode.workspace.isTrusted) return;
    try {
      const {folder, bridge, id} = workspace(uri);
      const summary = await bridge.request('sketchSummary', {id});
      const group = summary.group || [id];
      if (group[0] !== id) return;
      if (!vscode.workspace.getConfiguration('pairReview').get('autoOpen', true) &&
          !await vscode.window.showInformationMessage('Your agent requested a code sketch.', 'Open sketch')) return;
      // Each file gets a pinned custom editor in the same group. Show the primary file last.
      for (const member of [...group].reverse()) {
        const info = member === id ? summary : await bridge.request('sketchSummary', {id: member});
        await open(folder, member, info);
      }
    } catch (err) { showError(err); }
  }));
  context.subscriptions.push(vscode.commands.registerCommand('pairReview.openSketch', async () => {
    try {
      const files = await vscode.workspace.findFiles(pattern, '**/node_modules/**', 500);
      const items = [];
      let skipped = 0;
      for (const uri of files) {
        try {
          const {folder, bridge, id} = workspace(uri);
          const summary = await bridge.request('sketchSummary', {id});
          items.push({label: summary.target || summary.title, description: summary.status,
            detail: summary.createdAt, folder, id, summary});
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
      if (picked) await open(picked.folder, picked.id, picked.summary);
    } catch (err) { showError(err); }
  }));
}
module.exports = {registerSketches};

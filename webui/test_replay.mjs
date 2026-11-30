import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import {layoutCheckpointTree} from './static/checkpoint-layout.mjs';

const checkpoint = (seq, parent_seq = null, extra = {}) => ({
  seq, parent_seq, name: 'Checkpoint ' + seq, created_at: '2026-11-25T06:00:00Z', ...extra,
});
const workspace = (workspace_id, head_seq = 1, extra = {}) => ({
  workspace_id, head_seq, checkpoint_seq: 1, workflow_name: 'main.flow',
  process_id: 'root-' + workspace_id, status: 'running', process_status: 'blocked',
  read_only: true, protected: true, file_count: 1, created_at: '2026-11-25T06:01:00Z', ...extra,
});

function validateLayout(layout) {
  const nodes = new Map(layout.nodes.map(node => [node.id, node]));
  assert.equal(nodes.size, layout.nodes.length);
  for (const node of nodes.values()) {
    for (const number of [node.x, node.y, node.width, node.height]) assert.ok(Number.isFinite(number));
    assert.ok(node.x >= 0 && node.y >= 0);
    assert.ok(node.x + node.width <= layout.width);
    assert.ok(node.y + node.height <= layout.height);
  }
  for (const edge of layout.edges) {
    assert.ok(nodes.has(edge.parent) && nodes.has(edge.child));
    assert.ok(nodes.get(edge.child).y > nodes.get(edge.parent).y);
    assert.equal(nodes.get(edge.parent).kind, 'checkpoint', 'workspaces must always remain leaves');
  }
  for (let i = 0; i < layout.nodes.length; i++) {
    for (const other of layout.nodes.slice(i + 1)) {
      const node = layout.nodes[i];
      assert.ok(node.x + node.width <= other.x || other.x + other.width <= node.x
        || node.y + node.height <= other.y || other.y + other.height <= node.y, 'nodes must not overlap');
    }
  }
}

test('tree preserves checkpoint ancestry and adds independent protected workspace leaves', () => {
  const checkpoints = [checkpoint(1), checkpoint(2, 1), checkpoint(3, 1), checkpoint(4)];
  const workspaces = [workspace('a', 1), workspace('b', 1), workspace('1', 2)];
  const before = JSON.stringify({checkpoints, workspaces});
  const layout = layoutCheckpointTree(checkpoints, workspaces);
  validateLayout(layout);
  assert.deepEqual(layout.edges, [
    {parent: 1, child: 2}, {parent: 1, child: 3},
    {parent: 1, child: 'workspace:a'}, {parent: 1, child: 'workspace:b'},
    {parent: 2, child: 'workspace:1'},
  ]);
  assert.equal(layout.nodes.filter(node => node.kind === 'checkpoint').length, 4);
  assert.equal(layout.nodes.filter(node => node.kind === 'workspace').length, 3);
  assert.ok(layout.nodes.some(node => node.id === 1));
  assert.ok(layout.nodes.some(node => node.id === 'workspace:1'));
  assert.equal(JSON.stringify({checkpoints, workspaces}), before);
});

test('workspace follows its current head, including empty restore, and is replaced after finalization', () => {
  const checkpoints = [checkpoint(1), checkpoint(2, 1)];
  assert.equal(layoutCheckpointTree(checkpoints, [workspace('a', 2)]).edges.at(-1).parent, 2);
  assert.equal(layoutCheckpointTree(checkpoints, [workspace('a', 1)]).edges.at(-1).parent, 1);
  const empty = layoutCheckpointTree(checkpoints, [workspace('a', 0)]);
  assert.equal(empty.edges.some(edge => edge.child === 'workspace:a'), false);
  validateLayout(empty);
  const finalized = layoutCheckpointTree([...checkpoints, checkpoint(3, 2, {source_workspace_id: 'a'})], []);
  validateLayout(finalized);
  assert.equal(finalized.nodes.some(node => node.kind === 'workspace'), false);
  assert.ok(finalized.edges.some(edge => edge.parent === 2 && edge.child === 3));
});

test('empty trees stay finite and invalid ancestry is reported', () => {
  assert.deepEqual(layoutCheckpointTree([]), {nodes: [], edges: [], width: 0, height: 0});
  validateLayout(layoutCheckpointTree([], [workspace('a', 0)]));
  assert.throws(() => layoutCheckpointTree([checkpoint(1, 2)]), /父节点无效/);
  assert.throws(() => layoutCheckpointTree([checkpoint(1)], [workspace('a', 99)]), /父检查点无效/);
});

class Element {
  constructor(tag = 'div') {
    this.tagName = tag;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.clientWidth = 350;
    this.clientHeight = 500;
    this._text = '';
    this.className = '';
    this.classList = {
      add: name => this.classList.toggle(name, true),
      remove: name => this.classList.toggle(name, false),
      toggle: (name, value) => {
        const classes = new Set(this.className.split(' ').filter(Boolean));
        if (value) classes.add(name); else classes.delete(name);
        this.className = [...classes].join(' ');
      },
    };
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; this._text = ''; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  addEventListener(kind, callback) { this.listeners[kind] = callback; }
  getBoundingClientRect() { return {left: 0, top: 0}; }
  setPointerCapture() {}
}

const markup = await readFile(new URL('./static/replay.html', import.meta.url), 'utf8');
const pageSource = (await readFile(new URL('./static/replay.js', import.meta.url), 'utf8'))
  .replace(/^import .*;\r?\n/gm, '');
const clone = value => JSON.parse(JSON.stringify(value));
const flush = () => new Promise(resolve => setImmediate(resolve));

async function harness() {
  const elements = Object.fromEntries([...markup.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], new Element()]));
  const calls = [], timers = new Map(), windowListeners = {}, documentListeners = {};
  const data = {
    tree: {items: [checkpoint(1)], workspaces: [workspace('a')]},
    inspect: {
      workspace: workspace('a'), parent_seq: 1,
      items: [{file_id: 'f1', name: '<script>main.flow</script>', revision: 2}],
      changes: [{file_id: 'f1', status: 'modified', before_name: 'main.flow', after_name: 'main.flow',
        before_content: 'before\n', after_content: 'live\n', before_changed_lines: [0], after_changed_lines: [0]}],
    },
    inspectionStatus: 200, inspectionHandler: null, checkpointHandler: null, treeStatus: 200, prompts: 0,
  };
  let timerId = 0;
  const document = {
    hidden: false,
    getElementById: id => elements[id],
    createElement: tag => new Element(tag),
    createElementNS: (namespaceURI, tag) => Object.assign(new Element(tag), {namespaceURI}),
    addEventListener: (kind, callback) => { documentListeners[kind] = callback; },
  };
  const context = vm.createContext({
    document, layoutCheckpointTree, console,
    window: {
      setTimeout: (callback, delay) => { const id = ++timerId; timers.set(id, {callback, delay}); return id; },
      clearTimeout: id => timers.delete(id),
      addEventListener: (kind, callback) => { windowListeners[kind] = callback; },
      prompt: () => { data.prompts++; return 'new child'; },
    },
    ResizeObserver: class { observe() {} },
    fetch: async (url, options = {}) => {
      calls.push({url, ...options});
      let body, status = 200;
      if (url === '/api/checkpoints/tree') { body = clone(data.tree); status = data.treeStatus; }
      else if (url === '/api/workspaces/a/inspect') {
        if (data.inspectionHandler) return data.inspectionHandler();
        body = clone(data.inspect); status = data.inspectionStatus;
      } else if (url === '/api/checkpoints' && options.method === 'POST') {
        body = checkpoint(10, JSON.parse(options.body).parent_seq);
        data.tree.items.push(body);
      } else if (/^\/api\/checkpoints\/\d+\/diff$/.test(url)) {
        if (data.checkpointHandler) return data.checkpointHandler();
        body = {changes: []};
      } else throw new Error('Unexpected request: ' + url);
      return {ok: status < 400, status, json: async () => body};
    },
  });
  vm.runInContext(pageSource, context);
  await flush();
  const node = id => elements.treeScene.children.find(child => child.dataset.nodeId === String(id));
  const clickNode = async id => { await node(id).listeners.click(); await flush(); };
  return {elements, data, calls, timers, context, document, documentListeners, windowListeners, node, clickNode};
}

test('workspace renders as a selectable live leaf and remains read-only after refresh', async () => {
  const h = await harness();
  const {elements: el} = h;
  assert.match(el.eventCount.textContent, /1 个检查点 · 1 个 Workspace/);
  assert.match(h.node('workspace:a').className, /is-workspace/);
  assert.equal(el.treeScene.children[0].children[0].className, 'workspace-edge');
  await h.clickNode('workspace:a');
  assert.match(el.detailEyebrow.textContent, /WORKSPACE · 受保护/);
  assert.match(el.diffList.textContent, /root-a/);
  assert.match(el.diffList.textContent, /<script>main.flow<\/script>/);
  assert.match(el.diffList.textContent, /Workspace 当前内容/);
  assert.equal(el.checkoutButton.disabled, true);
  await el.checkoutButton.listeners.click(); // Even a programmatic click cannot bypass the guard.
  assert.equal(h.data.prompts, 0);
  assert.equal(h.calls.some(call => call.method === 'POST'), false);
  await vm.runInContext('loadTree()', h.context);
  assert.equal(el.checkoutButton.disabled, true);
  assert.equal(el.checkoutButton.textContent, '受保护 · 只读');
});

test('checkpoint actions still fork the chosen checkpoint rather than the live workspace', async () => {
  const h = await harness();
  await h.clickNode(1);
  assert.equal(h.elements.checkoutButton.disabled, false);
  await h.elements.checkoutButton.listeners.click();
  const created = h.calls.find(call => call.method === 'POST');
  assert.equal(created.url, '/api/checkpoints');
  assert.deepEqual(JSON.parse(created.body), {name: 'new child', parent_seq: 1});
  assert.equal(h.elements.checkoutButton.disabled, false);
});

test('automatic refresh preserves the viewport and selects the finalized checkpoint', async () => {
  const h = await harness();
  await h.clickNode('workspace:a');
  const view = {scale: .8, x: 12, y: 45};
  vm.runInContext('state.view = ' + JSON.stringify(view), h.context);
  h.data.tree.items.push(checkpoint(2, 1, {source_workspace_id: 'a'}));
  h.data.tree.workspaces = [];
  const timer = [...h.timers.values()].find(item => item.delay === 5000);
  assert.ok(timer);
  await timer.callback();
  await flush();
  assert.equal(h.node('workspace:a'), undefined);
  assert.equal(h.elements.detailSeq.textContent, '#2');
  assert.equal(h.elements.checkoutButton.disabled, false);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(state.view)', h.context)), view);
});

test('stale workspace details cannot overwrite a newer checkpoint selection', async () => {
  const h = await harness();
  let release;
  h.data.inspectionHandler = () => new Promise(resolve => { release = resolve; });
  const pending = h.node('workspace:a').listeners.click();
  await flush();
  await h.clickNode(1);
  release({ok: true, status: 200, json: async () => clone(h.data.inspect)});
  await pending;
  assert.equal(h.elements.detailSeq.textContent, '#1');
  assert.equal(h.elements.diffList.textContent.includes('root-a'), false);
  assert.equal(h.elements.checkoutButton.disabled, false);
});

test('a workspace disappearing while inspected refreshes the tree and clears stale actions', async () => {
  const h = await harness();
  h.data.inspectionStatus = 404;
  h.data.tree.workspaces = [];
  await h.clickNode('workspace:a');
  assert.equal(h.elements.detailEmpty.hidden, false);
  assert.equal(h.elements.checkoutButton.disabled, true);
  assert.equal(h.node('workspace:a'), undefined);
});

test('failed refresh cannot enable workspace actions, and hidden pages stop polling', async () => {
  const h = await harness();
  await h.clickNode('workspace:a');
  h.data.treeStatus = 503;
  await vm.runInContext('loadTree()', h.context);
  assert.equal(h.elements.checkoutButton.disabled, true);
  assert.match(h.elements.pageStatus.textContent, /HTTP 503/);
  h.document.hidden = true;
  h.documentListeners.visibilitychange();
  assert.equal(h.timers.size, 0);
  h.document.hidden = false;
  h.data.treeStatus = 200;
  await h.documentListeners.visibilitychange();
  await flush();
  assert.ok(h.timers.size > 0);
  h.windowListeners.pagehide();
  assert.equal(h.timers.size, 0);
});

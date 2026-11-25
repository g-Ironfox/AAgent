import { layoutCheckpointTree } from './checkpoint-layout.mjs';

const state = {
  checkpoints: [], workspaces: [], layout: null,
  view: {scale: 1, x: 0, y: 0}, requestId: 0, selected: null, busy: false,
};
const el = Object.fromEntries([
  'eventCount', 'refreshButton', 'eventList', 'detailEyebrow', 'detailTitle', 'detailMeta',
  'detailSeq', 'checkoutButton', 'detailEmpty', 'diffList', 'pageStatus',
  'treeScene', 'zoomIn', 'zoomOut', 'zoomValue', 'fitTree',
].map((id) => [id, document.getElementById(id)]));
const processStatuses = {
  ready: '就绪', running: '运行中', blocked: '等待中', waiting_for_input: '等待输入',
  completed: '已完成，等待封存', failed: '失败，等待封存', terminated: '已终止，等待封存',
  killed: '已结束，等待封存', lost: '状态丢失，等待封存',
};
let refreshTimer = null;
let drag = null;

function setStatus(message, error = false) {
  el.pageStatus.textContent = message;
  el.pageStatus.classList.toggle('error', error);
}

function formatTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value || '未知时间' : new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}

function workspaceStatus(workspace) {
  const status = workspace.process_status || workspace.status;
  return processStatuses[status] || status || '运行中';
}

function updateActions() {
  const protectedNode = state.selected?.kind === 'workspace';
  el.checkoutButton.disabled = state.busy || !state.selected || protectedNode;
  el.checkoutButton.textContent = protectedNode ? '受保护 · 只读' : 'Fork 子检查点';
  el.checkoutButton.title = protectedNode ? '运行中的 Workspace 由进程管理，不能编辑或 Fork' : '从所选检查点创建子检查点';
}

function clearSelection() {
  state.requestId++;
  state.selected = null;
  el.detailEyebrow.textContent = '节点详情';
  el.detailTitle.textContent = '选择一个节点';
  el.detailSeq.textContent = '';
  el.detailMeta.textContent = '';
  el.diffList.replaceChildren();
  el.diffList.hidden = true;
  el.detailEmpty.hidden = false;
  updateActions();
}

function applyViewport() {
  el.treeScene.style.transform = 'translate(' + state.view.x + 'px,' + state.view.y + 'px) scale(' + state.view.scale + ')';
  el.zoomValue.textContent = Math.round(state.view.scale * 100) + '%';
}

function fitTree() {
  if (!state.layout?.width || !el.eventList.clientWidth || !el.eventList.clientHeight) return;
  const {width} = state.layout;
  const scale = Math.max(.15, Math.min(1, (el.eventList.clientWidth - 36) / width));
  state.view = {scale, x: (el.eventList.clientWidth - width * scale) / 2, y: 24};
  applyViewport();
}

function zoomTree(factor, x = el.eventList.clientWidth / 2, y = el.eventList.clientHeight / 2) {
  const previous = state.view.scale;
  const scale = Math.max(.15, Math.min(2, previous * factor));
  state.view.x = x - (x - state.view.x) * scale / previous;
  state.view.y = y - (y - state.view.y) * scale / previous;
  state.view.scale = scale;
  applyViewport();
}

function renderTree() {
  state.layout = layoutCheckpointTree(state.checkpoints, state.workspaces);
  const positions = new Map(state.layout.nodes.map(node => [node.id, node]));
  el.treeScene.replaceChildren();
  el.treeScene.style.width = state.layout.width + 'px';
  el.treeScene.style.height = state.layout.height + 'px';
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.classList.add('tree-edges');
  svg.setAttribute('width', state.layout.width);
  svg.setAttribute('height', state.layout.height);
  svg.setAttribute('aria-hidden', 'true');
  for (const edge of state.layout.edges) {
    const parent = positions.get(edge.parent), child = positions.get(edge.child);
    const line = document.createElementNS(svg.namespaceURI, 'line');
    if (child.kind === 'workspace') line.classList.add('workspace-edge');
    line.setAttribute('x1', parent.x + parent.width / 2);
    line.setAttribute('y1', parent.y + parent.height);
    line.setAttribute('x2', child.x + child.width / 2);
    line.setAttribute('y2', child.y);
    svg.append(line);
  }
  el.treeScene.append(svg);
  for (const node of state.layout.nodes) {
    const workspace = node.kind === 'workspace';
    const item = workspace ? node.workspace : node.checkpoint;
    const button = document.createElement('button');
    const selected = state.selected?.id === node.id;
    const name = workspace ? item.workflow_name || 'Workspace' : item.name || '检查点';
    const label = workspace ? 'Workspace · ' + item.workspace_id.slice(0, 8) : '#' + item.seq;
    button.type = 'button';
    button.className = 'graph-node' + (workspace ? ' is-workspace' : '') + (selected ? ' selected' : '');
    button.dataset.nodeId = String(node.id);
    button.dataset.kind = node.kind;
    button.style.left = node.x + 'px';
    button.style.top = node.y + 'px';
    button.style.width = node.width + 'px';
    button.style.height = node.height + 'px';
    button.setAttribute('aria-pressed', String(selected));
    button.setAttribute('aria-label', name + ' · ' + label + (workspace ? '，' + workspaceStatus(item) + '，受保护，只读' : ''));
    button.title = name + ' · ' + (workspace ? item.workspace_id + ' · ' + workspaceStatus(item) : label) + ' · ' + formatTime(item.created_at);
    const title = document.createElement('strong');
    title.textContent = name;
    const meta = document.createElement('span');
    meta.className = 'graph-node-meta';
    const identity = document.createElement('small');
    identity.textContent = label;
    meta.append(identity);
    if (workspace) {
      const badge = document.createElement('small');
      badge.className = 'workspace-badge';
      badge.textContent = '受保护';
      meta.append(badge);
      const status = document.createElement('span');
      status.className = 'workspace-status';
      status.textContent = workspaceStatus(item);
      button.append(title, meta, status);
    } else {
      button.append(title, meta);
    }
    button.addEventListener('click', () => selectNode(node));
    el.treeScene.append(button);
  }
  el.eventCount.textContent = state.checkpoints.length + ' 个检查点 · ' + state.workspaces.length + ' 个 Workspace';
  applyViewport();
}

function renderContentPane(label, content, changedLines, missingText, lineClass) {
  const pane = document.createElement('section');
  pane.className = 'diff-pane';
  const heading = document.createElement('h3');
  heading.textContent = label;
  pane.append(heading);

  if (content == null) {
    const missing = document.createElement('p');
    missing.className = 'diff-pane-empty';
    missing.textContent = missingText;
    pane.append(missing);
    return pane;
  }

  const pre = document.createElement('pre');
  const lines = content ? content.split('\n') : [];
  if (content.endsWith('\n')) lines.pop();
  const changed = new Set(changedLines);
  if (!lines.length) {
    const empty = document.createElement('span');
    empty.className = 'diff-pane-empty';
    empty.textContent = '（空文件）';
    pre.append(empty);
  }
  lines.forEach((line, index) => {
    const row = document.createElement('span');
    row.className = 'diff-source-line' + (changed.has(index) ? ' ' + lineClass : '');
    const number = document.createElement('span');
    number.className = 'diff-line-number';
    number.textContent = String(index + 1);
    const text = document.createElement('span');
    text.className = 'diff-line-text';
    text.textContent = line.replace(/\r$/, '') || ' ';
    row.append(number, text);
    pre.append(row);
  });
  pane.append(pre);
  return pane;
}

function renderChanges(changes, workspace = false) {
  if (!changes.length) {
    const empty = document.createElement('p');
    empty.className = 'diff-empty';
    empty.textContent = workspace ? 'Workspace 与当前 head 检查点没有文件差异' : '此检查点与父节点没有文件差异';
    el.diffList.append(empty);
  }
  for (const change of changes) {
    const section = document.createElement('section');
    section.className = 'file-diff';
    const heading = document.createElement('header');
    const fileName = document.createElement('strong');
    fileName.textContent = change.after_name || change.before_name || change.file_id;
    const badge = document.createElement('span');
    badge.className = 'diff-status ' + change.status;
    badge.textContent = change.status;
    heading.append(fileName, badge);
    section.append(heading);
    if (change.before_name && change.after_name && change.before_name !== change.after_name) {
      const rename = document.createElement('p');
      rename.className = 'rename-meta';
      rename.textContent = change.before_name + ' → ' + change.after_name;
      section.append(rename);
    }
    const panes = document.createElement('div');
    panes.className = 'diff-content-pair';
    panes.append(
      renderContentPane(workspace ? '当前 head 检查点' : '父检查点', change.before_content, change.before_changed_lines || [], '此时文件尚不存在', 'diff-source-deleted'),
      renderContentPane(workspace ? 'Workspace 当前内容' : '当前检查点', change.after_content, change.after_changed_lines || [], '此时文件已删除', 'diff-source-added'),
    );
    section.append(panes);
    el.diffList.append(section);
  }
}

function renderWorkspaceInfo(workspace, files) {
  const section = document.createElement('section');
  section.className = 'workspace-info';
  const note = document.createElement('p');
  note.className = 'workspace-protection';
  note.textContent = '受保护的运行空间：仅可查看，由所属进程写入。不能编辑或 Fork；root 进程结束后自动保存为检查点。';
  const details = document.createElement('dl');
  const fields = [
    ['Workspace ID', workspace.workspace_id], ['Root Process ID', workspace.process_id],
    ['最初来源', '#' + workspace.checkpoint_seq],
    ['当前 head', workspace.head_seq ? '#' + workspace.head_seq : '空空间'],
    ['进程状态', workspaceStatus(workspace)], ['创建时间', formatTime(workspace.created_at)],
  ];
  for (const [name, value] of fields) {
    const term = document.createElement('dt'), description = document.createElement('dd');
    term.textContent = name;
    description.textContent = value || '—';
    details.append(term, description);
  }
  const inventory = document.createElement('details');
  const summary = document.createElement('summary');
  summary.textContent = '当前文件 · ' + files.length;
  const list = document.createElement('ul');
  for (const file of files) {
    const item = document.createElement('li');
    item.textContent = file.name + ' · revision ' + file.revision;
    list.append(item);
  }
  inventory.append(summary, list);
  section.append(note, details, inventory);
  el.diffList.append(section);
}

async function selectNode(node) {
  const requestId = ++state.requestId;
  state.selected = node;
  const workspace = node.kind === 'workspace';
  const item = workspace ? node.workspace : node.checkpoint;
  renderTree();
  el.detailTitle.textContent = workspace ? item.workflow_name || 'Workspace' : item.name || '检查点';
  el.detailSeq.textContent = workspace ? 'W · ' + item.workspace_id.slice(0, 8) : '#' + item.seq;
  el.detailSeq.title = workspace ? item.workspace_id : '#' + item.seq;
  el.detailEyebrow.textContent = workspace ? 'WORKSPACE · 受保护' : '检查点差异';
  el.detailMeta.textContent = workspace
    ? workspaceStatus(item) + ' · 来源 #' + item.checkpoint_seq + ' · 当前 head ' + (item.head_seq ? '#' + item.head_seq : '空空间')
    : (item.parent_seq == null ? '根节点' : '父节点 #' + item.parent_seq) + ' · ' + formatTime(item.created_at);
  updateActions();
  el.detailEmpty.hidden = true;
  el.diffList.hidden = false;
  el.diffList.replaceChildren();
  try {
    const url = workspace
      ? '/api/workspaces/' + encodeURIComponent(item.workspace_id) + '/inspect'
      : '/api/checkpoints/' + item.seq + '/diff';
    const response = await fetch(url, { cache: 'no-store' });
    const body = await response.json().catch(() => ({}));
    if (requestId !== state.requestId) return;
    if (!response.ok) {
      if (workspace && response.status === 404) {
        clearSelection();
        setStatus('Workspace 已结束，正在更新检查点树…');
        if (!state.busy) await loadTree({silent: true});
        return;
      }
      throw new Error(body.error || 'HTTP ' + response.status);
    }
    if (workspace) renderWorkspaceInfo(body.workspace, body.items || []);
    renderChanges(body.changes || [], workspace);
  } catch (error) {
    if (requestId === state.requestId) setStatus(error.message || '读取详情失败', true);
  }
}

function scheduleRefresh() {
  window.clearTimeout(refreshTimer);
  if (!document.hidden) refreshTimer = window.setTimeout(() => loadTree({silent: true}), 5000);
}

async function loadTree({silent = false, fit = false} = {}) {
  if (state.busy || drag) { scheduleRefresh(); return; }
  state.busy = true;
  el.refreshButton.disabled = true;
  updateActions();
  if (!silent) setStatus('正在读取检查点树…');
  try {
    const response = await fetch('/api/checkpoints/tree', { cache: 'no-store' });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || 'HTTP ' + response.status);
    const wasEmpty = !state.layout?.nodes.length;
    layoutCheckpointTree(body.items || [], body.workspaces || []);
    state.checkpoints = body.items || [];
    state.workspaces = body.workspaces || [];
    renderTree();
    if (fit || wasEmpty) fitTree();
    if (state.selected) {
      let selected = state.layout.nodes.find(node => node.id === state.selected.id);
      if (!selected && state.selected.kind === 'workspace') {
        const workspaceId = state.selected.workspace.workspace_id;
        selected = state.layout.nodes.filter(node => node.kind === 'checkpoint' && node.checkpoint.source_workspace_id === workspaceId)
          .sort((a, b) => b.checkpoint.seq - a.checkpoint.seq)[0];
      }
      if (selected) await selectNode(selected);
      else { clearSelection(); renderTree(); }
    }
    if (!silent) setStatus('');
  } catch (error) {
    setStatus(error.message || '读取失败', true);
  } finally {
    state.busy = false;
    el.refreshButton.disabled = false;
    updateActions();
    scheduleRefresh();
  }
}

el.checkoutButton.addEventListener('click', async () => {
  const source = state.selected;
  if (!source || source.kind !== 'checkpoint' || state.busy) return;
  const name = window.prompt('子检查点名称', (source.checkpoint.name || 'checkpoint') + ' · fork');
  if (name === null) return;
  if (!name.trim()) {
    setStatus('检查点名称不能为空', true);
    return;
  }
  state.busy = true;
  updateActions();
  try {
    const response = await fetch('/api/checkpoints', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim(), parent_seq: source.checkpoint.seq }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || 'HTTP ' + response.status);
    state.busy = false;
    await loadTree();
    setStatus('已 fork 子检查点 #' + body.seq);
  } catch (error) {
    setStatus(error.message || 'Fork 失败', true);
  } finally {
    state.busy = false;
    updateActions();
    scheduleRefresh();
  }
});

el.zoomIn.addEventListener('click', () => zoomTree(1.25));
el.zoomOut.addEventListener('click', () => zoomTree(1 / 1.25));
el.fitTree.addEventListener('click', fitTree);
el.eventList.addEventListener('wheel', (event) => {
  event.preventDefault();
  const rect = el.eventList.getBoundingClientRect();
  zoomTree(Math.exp(-event.deltaY * .0015), event.clientX - rect.left, event.clientY - rect.top);
}, {passive: false});
el.eventList.addEventListener('pointerdown', (event) => {
  if (event.button !== 0 || event.target.closest('button')) return;
  drag = {id: event.pointerId, x: event.clientX, y: event.clientY, originX: state.view.x, originY: state.view.y};
  el.eventList.setPointerCapture(event.pointerId);
  el.eventList.classList.add('dragging');
});
el.eventList.addEventListener('pointermove', (event) => {
  if (!drag || drag.id !== event.pointerId) return;
  state.view.x = drag.originX + event.clientX - drag.x;
  state.view.y = drag.originY + event.clientY - drag.y;
  applyViewport();
});
function endDrag() {
  drag = null;
  el.eventList.classList.remove('dragging');
}
el.eventList.addEventListener('pointerup', endDrag);
el.eventList.addEventListener('pointercancel', endDrag);
el.eventList.addEventListener('lostpointercapture', endDrag);
el.eventList.addEventListener('keydown', (event) => {
  if (event.target !== el.eventList) return;
  if (event.key === '+' || event.key === '=') zoomTree(1.25);
  else if (event.key === '-') zoomTree(1 / 1.25);
  else if (event.key === '0') fitTree();
  else return;
  event.preventDefault();
});
new ResizeObserver(() => { if (!drag) fitTree(); }).observe(el.eventList);
el.refreshButton.addEventListener('click', () => loadTree());
document.addEventListener('visibilitychange', () => {
  if (document.hidden) window.clearTimeout(refreshTimer);
  else loadTree({silent: true});
});
window.addEventListener('pagehide', () => window.clearTimeout(refreshTimer));
loadTree({fit: true});

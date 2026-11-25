import { layoutCheckpointTree } from './checkpoint-layout.mjs';

const state = { checkpoints: [], layout: null, view: {scale: 1, x: 0, y: 0}, requestId: 0, selected: null, busy: false };
const el = Object.fromEntries([
  'eventCount', 'refreshButton', 'eventList', 'detailEyebrow', 'detailTitle', 'detailMeta',
  'detailSeq', 'checkoutButton', 'detailEmpty', 'diffList', 'pageStatus',
  'treeScene', 'zoomIn', 'zoomOut', 'zoomValue', 'fitTree',
].map((id) => [id, document.getElementById(id)]));

function setStatus(message, error = false) {
  el.pageStatus.textContent = message;
  el.pageStatus.classList.toggle('error', error);
}

function formatTime(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value || '未知时间' : new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' }).format(date);
}

function applyViewport() {
  el.treeScene.style.transform = 'translate(' + state.view.x + 'px,' + state.view.y + 'px) scale(' + state.view.scale + ')';
  el.zoomValue.textContent = Math.round(state.view.scale * 100) + '%';
}

function fitTree() {
  if (!state.layout || !el.eventList.clientWidth || !el.eventList.clientHeight) return;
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
  state.layout = layoutCheckpointTree(state.checkpoints);
  const positions = new Map(state.layout.nodes.map(node => [node.checkpoint.seq, node]));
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
    line.setAttribute('x1', parent.x + parent.width / 2);
    line.setAttribute('y1', parent.y + parent.height);
    line.setAttribute('x2', child.x + child.width / 2);
    line.setAttribute('y2', child.y);
    svg.append(line);
  }
  el.treeScene.append(svg);
  for (const node of state.layout.nodes) {
    const checkpoint = node.checkpoint;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'graph-node' + (state.selected?.seq === checkpoint.seq ? ' selected' : '');
    button.style.left = node.x + 'px';
    button.style.top = node.y + 'px';
    button.style.width = node.width + 'px';
    button.style.height = node.height + 'px';
    button.setAttribute('aria-pressed', String(state.selected?.seq === checkpoint.seq));
    button.setAttribute('aria-label', (checkpoint.name || '检查点') + ' #' + checkpoint.seq);
    button.title = (checkpoint.name || '检查点') + (checkpoint.seq ? ' · ' + formatTime(checkpoint.created_at) : '');
    const title = document.createElement('strong');
    title.textContent = checkpoint.name || '检查点';
    const meta = document.createElement('span');
    meta.className = 'graph-node-meta';
    const seq = document.createElement('small');
    const date = new Date(checkpoint.created_at);
    const time = checkpoint.seq && !Number.isNaN(date.getTime())
      ? ' · ' + new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(date)
      : '';
    seq.textContent = '#' + checkpoint.seq + time;
    meta.append(seq);
    button.append(title, meta);
    button.addEventListener('click', () => selectCheckpoint(checkpoint));
    el.treeScene.append(button);
  }
  el.eventCount.textContent = state.checkpoints.length + ' 个检查点';
  applyViewport();
}

function renderContentPane(label, content, changedLines, missingText, lineClass) {
  const pane = document.createElement('section');
  pane.className = 'diff-pane';
  const heading = document.createElement('h3');
  heading.textContent = label;
  pane.append(heading);

  if (content === null) {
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

async function selectCheckpoint(checkpoint) {
  const requestId = ++state.requestId;
  state.selected = checkpoint;
  renderTree();
  el.detailTitle.textContent = checkpoint.name || '检查点';
  el.detailSeq.textContent = '#' + checkpoint.seq;
  el.detailEyebrow.textContent = '检查点差异';
  el.detailMeta.textContent = checkpoint.parent_seq == null
    ? '根节点 · ' + formatTime(checkpoint.created_at)
    : '父节点 #' + checkpoint.parent_seq + ' · ' + formatTime(checkpoint.created_at);
  el.checkoutButton.disabled = state.busy;
  el.detailEmpty.hidden = true;
  el.diffList.hidden = false;
  el.diffList.replaceChildren();
  try {
    const response = await fetch('/api/checkpoints/' + checkpoint.seq + '/diff', { cache: 'no-store' });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || 'HTTP ' + response.status);
    if (requestId !== state.requestId) return;
    if (!body.changes.length) {
      const empty = document.createElement('p');
      empty.className = 'diff-empty';
      empty.textContent = checkpoint.parent_seq == null ? '根检查点没有文件差异' : '此检查点与父节点没有文件差异';
      el.diffList.append(empty);
    }
    for (const change of body.changes) {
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
        renderContentPane('检查点前', change.before_content, change.before_changed_lines || [], '此时文件尚不存在', 'diff-source-deleted'),
        renderContentPane('检查点后', change.after_content, change.after_changed_lines || [], '此时文件已删除', 'diff-source-added'),
      );
      section.append(panes);
      el.diffList.append(section);
    }
  } catch (error) {
    if (requestId === state.requestId) setStatus(error.message || '读取差异失败', true);
  }
}

async function loadTree() {
  state.busy = true;
  el.refreshButton.disabled = true;
  setStatus('正在读取检查点树…');
  try {
    const response = await fetch('/api/checkpoints/tree', { cache: 'no-store' });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || 'HTTP ' + response.status);
    state.checkpoints = body.items || [];
    renderTree();
    fitTree();
    if (state.selected) {
      const selected = state.checkpoints.find((item) => item.seq === state.selected.seq);
      if (selected) await selectCheckpoint(selected);
    }
    setStatus('');
  } catch (error) {
    setStatus(error.message || '读取失败', true);
  } finally {
    state.busy = false;
    el.refreshButton.disabled = false;
    el.checkoutButton.disabled = !state.selected;
  }
}

el.checkoutButton.addEventListener('click', async () => {
  if (!state.selected || state.busy) return;
  const name = window.prompt('子检查点名称', (state.selected.name || 'checkpoint') + ' · fork');
  if (name === null) return;
  if (!name.trim()) {
    setStatus('检查点名称不能为空', true);
    return;
  }
  state.busy = true;
  el.checkoutButton.disabled = true;
  try {
    const response = await fetch('/api/checkpoints', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim(), parent_seq: state.selected.seq }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.error || 'HTTP ' + response.status);
    await loadTree();
    setStatus('已 fork 子检查点 #' + body.seq);
  } catch (error) {
    setStatus(error.message || 'Fork 失败', true);
  } finally {
    state.busy = false;
    el.checkoutButton.disabled = !state.selected;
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
let drag = null;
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
el.refreshButton.addEventListener('click', loadTree);
loadTree();

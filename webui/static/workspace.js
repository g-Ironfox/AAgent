import {
  createCheckpoint,
  createCheckpointFile,
  deleteCheckpointFile,
  fetchCheckpointFile,
  fetchCheckpointFiles,
  fetchCheckpoints,
  updateCheckpointFile,
  updateCheckpointFilePin,
} from './file-api.js';
import { parseWorkflowFile } from './workflow-file.mjs';
import { createWorkflowPanel } from './workspace-workflow.js';

const state = {
  view: 'text', items: [], current: null, saved: null, mode: 'preview', busy: false,
  checkpoints: [], checkpointSeq: null,
};
const el = Object.fromEntries([
  'createButton', 'checkpointButton', 'restoreButton', 'checkpointSelect', 'searchInput', 'fileList', 'fileCount', 'name', 'fileName',
  'fileContent', 'filePreview', 'fileEmpty', 'fileId', 'updatedAt',
  'runtimeRead', 'runtimeWrite', 'requiredRead', 'requiredWrite',
  'checkpointRead', 'checkpointCreate', 'checkpointRestore',
  'pinButton', 'downloadButton', 'deleteButton', 'cancelButton', 'editButton',
  'saveStatus', 'characterCount', 'workflowButton', 'workflowPanel', 'workflowVersion', 'workflowDescription',
  'workflowCanvasPreview', 'workflowCanvasMeta', 'canvasExportButton', 'inputPorts', 'outputPorts',
  'remoteTools', 'remoteToolCount',
].map((id) => [id, document.getElementById(id)]));
el.name = el.fileName;
const workflowPanel = createWorkflowPanel({
  getFileName: () => el.name.value.trim() || state.current?.name || 'workflow.flow',
  onChange(content) {
    el.fileContent.value = content;
    el.filePreview.textContent = content;
    setStatus('');
    updateControls();
  },
  onError(message) { setStatus(message, 'error'); },
});

function refreshWorkflowPanel() {
  if (state.view === 'workflow' && !workflowPanel.setContent(el.fileContent.value)) state.view = 'text';
}

function changed() {
  const permissions = readPermissions();
  return Boolean(state.current && state.saved)
    && (el.name.value.trim() !== state.saved.name || el.fileContent.value !== state.saved.content
      || JSON.stringify(permissions) !== JSON.stringify(state.saved.permissions));
}

function readPermissions() {
  return {
    runtime: { read: Number(el.runtimeRead.value), write: Number(el.runtimeWrite.value) },
    required: { read: Number(el.requiredRead.value), write: Number(el.requiredWrite.value) },
    checkpoints: { read: el.checkpointRead.checked, create: el.checkpointCreate.checked, restore: el.checkpointRestore.checked },
  };
}

function setStatus(text, kind = '') {
  el.saveStatus.textContent = text;
  el.saveStatus.className = 'save-status ' + kind;
}

function updateControls() {
  const active = Boolean(state.current);
  const busy = state.busy;
  const dirty = changed();
  el.name.disabled = !active || busy || state.mode !== 'edit';
  el.fileContent.disabled = !active || busy || state.mode !== 'edit';
  for (const input of [el.runtimeRead, el.runtimeWrite, el.requiredRead, el.requiredWrite,
    el.checkpointRead, el.checkpointCreate, el.checkpointRestore]) {
    input.disabled = !active || busy || state.mode !== 'edit';
  }
  el.createButton.disabled = busy || state.checkpointSeq === null;
  el.checkpointButton.disabled = busy;
  el.restoreButton.disabled = busy || state.checkpointSeq === null;
  el.checkpointSelect.disabled = busy || state.mode === 'edit';
  el.pinButton.disabled = !active || busy || state.mode === 'edit';
  el.pinButton.textContent = state.current && state.current.pinned ? '已钉住' : '钉住';
  el.pinButton.setAttribute('aria-pressed', String(Boolean(state.current && state.current.pinned)));
  el.downloadButton.disabled = !active || busy;
  el.deleteButton.disabled = !active || busy;
  el.editButton.disabled = !active || busy || (state.mode === 'edit' && (!dirty || !el.name.value.trim()));
  el.editButton.textContent = state.mode === 'edit' ? '保存' : '编辑';
  el.cancelButton.hidden = state.mode !== 'edit';
  el.cancelButton.disabled = !active || busy;
  el.fileEmpty.hidden = active;
  const workflowView = active && state.view === 'workflow';
  const isWorkflow = active && (workflowView || Boolean(parseWorkflowFile(el.fileContent.value)));
  el.workflowButton.hidden = !isWorkflow;
  el.workflowButton.disabled = busy;
  el.workflowButton.textContent = workflowView ? '文本视图' : 'Workflow 视图';
  el.workflowButton.setAttribute('aria-pressed', String(workflowView));
  el.workflowPanel.hidden = !workflowView;
  workflowPanel.setEditing(state.mode === 'edit', busy);
  el.filePreview.hidden = !active || state.mode !== 'preview' || workflowView;
  el.fileContent.hidden = !active || state.mode !== 'edit' || workflowView;
  el.downloadButton.title = isWorkflow ? '下载 Workflow JSON' : '下载 Markdown';
  el.characterCount.textContent = Array.from(el.fileContent.value).length + ' 字';
  renderList();
}

function renderList() {
  const query = el.searchInput.value.trim().toLocaleLowerCase();
  const visible = state.items.filter((item) => item.name.toLocaleLowerCase().includes(query));
  el.fileCount.textContent = state.items.length + ' 个文件';
  el.fileList.replaceChildren();
  if (!visible.length) {
    const empty = document.createElement('p');
    empty.className = 'list-empty';
    empty.textContent = state.items.length ? '没有匹配的文件' : '还没有文件';
    el.fileList.append(empty);
    return;
  }
  visible.forEach((item) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'file-item' + (item.file_id === (state.current && state.current.file_id) ? ' active' : '');
    const title = document.createElement('strong');
    title.textContent = item.name || '未命名文件';
    const meta = document.createElement('small');
    meta.className = item.pinned ? 'pinned' : '';
    meta.textContent = (item.pinned ? '已钉住 · ' : '') + formatDate(item.updated_at);
    button.append(title, meta);
    button.addEventListener('click', () => selectFile(item.file_id));
    el.fileList.append(button);
  });
}

function formatDate(value) {
  if (!value) return '尚未更新';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { hour12: false });
}

function clearEditor() {
  state.current = null;
  state.saved = null;
  state.mode = 'preview';
  el.name.value = '';
  el.fileContent.value = '';
  el.filePreview.textContent = '';
  el.fileId.textContent = '';
  el.updatedAt.textContent = '';
}

function renderCheckpointSelect() {
  el.checkpointSelect.replaceChildren();
  for (const checkpoint of state.checkpoints) {
    const option = document.createElement('option');
    option.value = String(checkpoint.seq);
    option.textContent = '#' + checkpoint.seq + ' · ' + (checkpoint.name || '检查点');
    option.selected = checkpoint.seq === state.checkpointSeq;
    el.checkpointSelect.append(option);
  }
  el.checkpointSelect.disabled = state.busy || state.mode === 'edit' || !state.checkpoints.length;
}

async function loadCheckpoints(selectSeq = null) {
  const result = await fetchCheckpoints();
  state.checkpoints = result.items;
  if (!state.checkpoints.length) {
    state.checkpointSeq = null;
    renderCheckpointSelect();
    clearEditor();
    renderList();
    return;
  }
  const wanted = selectSeq ?? state.checkpointSeq;
  state.checkpointSeq = state.checkpoints.some((item) => item.seq === wanted)
    ? wanted
    : state.checkpoints[0].seq;
  renderCheckpointSelect();
}

async function loadFiles() {
  if (state.checkpointSeq === null) {
    state.items = [];
    clearEditor();
    renderList();
    updateControls();
    return;
  }
  state.busy = true;
  setStatus('正在读取…');
  updateControls();
  const seq = state.checkpointSeq;
  try {
    state.items = await fetchCheckpointFiles(seq);
    if (state.current && state.items.some((item) => item.file_id === state.current.file_id)) {
      applyFile(await fetchCheckpointFile(seq, state.current.file_id));
    } else if (state.items.length) {
      applyFile(await fetchCheckpointFile(seq, state.items[0].file_id));
    } else {
      clearEditor();
    }
    setStatus('已同步', 'success');
  } catch (error) {
    setStatus(error.message || '读取失败', 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

async function switchCheckpoint(seq) {
  if (state.busy || seq === state.checkpointSeq) return;
  if (changed() && !window.confirm('当前修改尚未保存，仍要切换检查点吗？')) {
    renderCheckpointSelect();
    return;
  }
  state.checkpointSeq = seq;
  clearEditor();
  renderCheckpointSelect();
  await loadFiles();
}

function applyFile(item) {
  state.current = item;
  const permissions = {
    runtime: { read: 0, write: 0 }, required: { read: 0, write: 0 },
    ...item.permissions,
    checkpoints: { read: false, create: false, restore: false, ...item.permissions?.checkpoints },
  };
  state.saved = { name: item.name, content: item.content, permissions };
  el.runtimeRead.value = permissions.runtime.read;
  el.runtimeWrite.value = permissions.runtime.write;
  el.requiredRead.value = permissions.required.read;
  el.requiredWrite.value = permissions.required.write;
  el.checkpointRead.checked = permissions.checkpoints.read;
  el.checkpointCreate.checked = permissions.checkpoints.create;
  el.checkpointRestore.checked = permissions.checkpoints.restore;
  el.name.value = item.name;
  el.fileContent.value = item.content;
  el.filePreview.textContent = item.content;
  el.fileId.textContent = item.file_id;
  el.updatedAt.textContent = '更新于 ' + formatDate(item.updated_at);
  refreshWorkflowPanel();
  updateControls();
}

async function selectFile(id) {
  if (state.busy || !state.checkpointSeq || (state.current && id === state.current.file_id)) return;
  if (changed() && !window.confirm('当前修改尚未保存，仍要切换文件吗？')) return;
  state.busy = true;
  updateControls();
  try {
    state.mode = 'preview';
    applyFile(await fetchCheckpointFile(state.checkpointSeq, id));
    setStatus('已同步', 'success');
  } catch (error) {
    setStatus(error.message, 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

async function createNew() {
  if (state.busy || state.checkpointSeq === null) return;
  if (changed() && !window.confirm('当前修改尚未保存，仍要新建文件吗？')) return;
  state.busy = true;
  setStatus('正在新建…');
  updateControls();
  try {
    const item = await createCheckpointFile(state.checkpointSeq, '未命名文件');
    state.items.unshift(item);
    state.mode = 'edit';
    applyFile(item);
    setStatus('已创建', 'success');
    el.name.focus();
    el.name.select();
  } catch (error) {
    setStatus(error.message, 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

async function createEmptyCheckpoint() {
  if (state.busy) return;
  const name = window.prompt('新检查点名称', '初始检查点');
  if (name === null) return;
  if (!name.trim()) {
    setStatus('检查点名称不能为空', 'error');
    return;
  }
  state.busy = true;
  setStatus('正在创建检查点…');
  updateControls();
  try {
    const checkpoint = await createCheckpoint(name.trim());
    await loadCheckpoints(checkpoint.seq);
    clearEditor();
    await loadFiles();
    setStatus('检查点已创建 · #' + checkpoint.seq, 'success');
  } catch (error) {
    setStatus(error.message || '创建失败', 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

async function forkCurrentCheckpoint() {
  if (state.busy || state.checkpointSeq === null) return;
  if (changed() && !window.confirm('当前修改尚未保存，仍要 fork 检查点吗？')) return;
  const source = state.checkpoints.find((item) => item.seq === state.checkpointSeq);
  const name = window.prompt('子检查点名称', (source?.name || 'checkpoint') + ' · fork');
  if (name === null) return;
  if (!name.trim()) {
    setStatus('检查点名称不能为空', 'error');
    return;
  }
  state.busy = true;
  setStatus('正在 fork…');
  updateControls();
  try {
    const checkpoint = await createCheckpoint(name.trim(), state.checkpointSeq);
    await loadCheckpoints(checkpoint.seq);
    clearEditor();
    await loadFiles();
    setStatus('已 fork 出子检查点 · #' + checkpoint.seq, 'success');
  } catch (error) {
    setStatus(error.message || 'fork 失败', 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

async function saveCurrent() {
  if (!state.current || state.busy || !changed() || !el.name.value.trim()) return;
  if ([el.runtimeRead, el.runtimeWrite, el.requiredRead, el.requiredWrite].some((input) => !input.validity.valid)) {
    setStatus('权限等级必须是非负整数', 'error');
    return;
  }
  if (state.view === 'workflow') {
    try { workflowPanel.validate(); }
    catch (error) { setStatus(error.message, 'error'); return; }
  }
  const workflow = parseWorkflowFile(el.fileContent.value);
  if (workflow && JSON.stringify(JSON.parse(el.fileContent.value)) !== JSON.stringify(workflow)) {
    el.fileContent.value = JSON.stringify(workflow, null, 2) + '\n';
    el.filePreview.textContent = el.fileContent.value;
  }
  state.busy = true;
  setStatus('正在保存…');
  updateControls();
  try {
    const saved = await updateCheckpointFile(
      state.checkpointSeq, state.current.file_id, el.name.value.trim(),
      el.fileContent.value, state.current.revision, readPermissions(),
    );
    state.mode = 'preview';
    const index = state.items.findIndex((item) => item.file_id === saved.file_id);
    if (index >= 0) state.items[index] = saved;
    applyFile(saved);
    setStatus('已保存', 'success');
  } catch (error) {
    setStatus(error.message, 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

async function togglePin() {
  if (!state.current || state.busy) return;
  state.busy = true;
  updateControls();
  try {
    const updated = await updateCheckpointFilePin(
      state.checkpointSeq, state.current.file_id, !state.current.pinned, state.current.revision,
    );
    const index = state.items.findIndex((item) => item.file_id === updated.file_id);
    if (index >= 0) state.items[index] = updated;
    applyFile(updated);
    setStatus(updated.pinned ? '已钉住' : '已取消钉住', 'success');
  } catch (error) {
    setStatus(error.message, 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

async function removeCurrent() {
  if (!state.current || state.busy || !window.confirm('确定删除“' + state.current.name + '”吗？')) return;
  state.busy = true;
  updateControls();
  try {
    await deleteCheckpointFile(state.checkpointSeq, state.current.file_id, state.current.revision);
    state.items = state.items.filter((item) => item.file_id !== state.current.file_id);
    state.current = null;
    state.saved = null;
    state.mode = 'preview';
    el.name.value = '';
    el.fileContent.value = '';
    el.filePreview.textContent = '';
    el.fileId.textContent = '';
    el.updatedAt.textContent = '';
    if (state.items.length) applyFile(await fetchCheckpointFile(state.checkpointSeq, state.items[0].file_id));
    setStatus('已删除', 'success');
  } catch (error) {
    setStatus(error.message, 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

el.workflowButton.addEventListener('click', () => {
  if (!state.current || state.busy) return;
  if (state.view === 'workflow') state.view = 'text';
  else if (workflowPanel.setContent(el.fileContent.value)) state.view = 'workflow';
  setStatus('');
  updateControls();
});
el.createButton.addEventListener('click', createNew);
el.checkpointButton.addEventListener('click', createEmptyCheckpoint);
el.restoreButton.addEventListener('click', forkCurrentCheckpoint);
el.checkpointSelect.addEventListener('change', () => {
  switchCheckpoint(Number(el.checkpointSelect.value));
});
el.searchInput.addEventListener('input', renderList);
el.editButton.addEventListener('click', () => {
  if (state.mode === 'edit') saveCurrent();
  else { state.mode = 'edit'; setStatus(''); updateControls(); }
});
el.cancelButton.addEventListener('click', () => {
  if (!state.saved) return;
  el.name.value = state.saved.name;
  el.fileContent.value = state.saved.content;
  el.filePreview.textContent = state.saved.content;
  el.runtimeRead.value = state.saved.permissions.runtime.read;
  el.runtimeWrite.value = state.saved.permissions.runtime.write;
  el.requiredRead.value = state.saved.permissions.required.read;
  el.requiredWrite.value = state.saved.permissions.required.write;
  el.checkpointRead.checked = state.saved.permissions.checkpoints.read;
  el.checkpointCreate.checked = state.saved.permissions.checkpoints.create;
  el.checkpointRestore.checked = state.saved.permissions.checkpoints.restore;
  refreshWorkflowPanel();
  state.mode = 'preview';
  setStatus('');
  updateControls();
});
el.pinButton.addEventListener('click', togglePin);
el.deleteButton.addEventListener('click', removeCurrent);
el.downloadButton.addEventListener('click', () => {
  if (!state.current) return;
  const workflow = parseWorkflowFile(state.current.content);
  const isWorkflow = Boolean(workflow);
  const content = workflow ? JSON.stringify(workflow, null, 2) + '\n' : state.current.content;
  const blob = new Blob([content], { type: isWorkflow ? 'application/json;charset=utf-8' : 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  const name = state.current.name || 'file';
  link.download = isWorkflow ? name : name + '.md';
  link.click();
  URL.revokeObjectURL(url);
});
el.name.addEventListener('input', () => { setStatus(''); updateControls(); });
el.fileContent.addEventListener('input', () => {
  el.filePreview.textContent = el.fileContent.value;
  setStatus('');
  updateControls();
});
for (const input of [el.runtimeRead, el.runtimeWrite, el.requiredRead, el.requiredWrite,
    el.checkpointRead, el.checkpointCreate, el.checkpointRestore]) {
  input.addEventListener('input', () => { setStatus(''); updateControls(); });
}
document.addEventListener('keydown', (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's' && state.mode === 'edit') {
    event.preventDefault();
    saveCurrent();
  }
});

async function init() {
  state.busy = true;
  setStatus('正在读取检查点…');
  updateControls();
  try {
    await loadCheckpoints();
    await loadFiles();
  } catch (error) {
    setStatus(error.message || '读取失败', 'error');
  } finally {
    state.busy = false;
    updateControls();
  }
}

init();

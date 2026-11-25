const timeoutMs = 8000;

async function request(path, options = {}) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(path, { cache: 'no-store', ...options, signal: controller.signal });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const details = Array.isArray(body.detail)
        ? body.detail.map((item) => item.msg).join('; ')
        : body.detail;
      throw new Error(body.error || details || 'HTTP ' + response.status);
    }
    return body;
  } finally {
    window.clearTimeout(timeout);
  }
}

async function collect(path) {
  const items = [];
  let beforeSeq = null;
  for (;;) {
    const query = new URLSearchParams({ limit: '100' });
    if (beforeSeq !== null) query.set('before_seq', String(beforeSeq));
    const page = await request(path + '?' + query);
    items.push(...page.items);
    if (!page.has_more) return items;
    beforeSeq = page.next_before_seq;
  }
}

export const fetchCheckpoints = () => collect('/api/checkpoints').then((items) => ({ items }));
export const fetchCheckpoint = (seq) => request('/api/checkpoints/' + seq);
export const createCheckpoint = (name, parentSeq = null) => request('/api/checkpoints', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ name, ...(parentSeq === null ? {} : { parent_seq: parentSeq }) }),
});
export const renameCheckpoint = (seq, name) => request('/api/checkpoints/' + seq, {
  method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }),
});
export const deleteCheckpoint = (seq) => request('/api/checkpoints/' + seq, { method: 'DELETE' });
export const fetchCheckpointFiles = async (seq) => (await request('/api/checkpoints/' + seq + '/files')).items;
export const fetchCheckpointFile = (seq, id) => request('/api/checkpoints/' + seq + '/files/' + encodeURIComponent(id));
export const createCheckpointFile = (seq, name, content = '') => request('/api/checkpoints/' + seq + '/files', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, content }),
});
export const updateCheckpointFile = (seq, id, name, content, revision, permissions) =>
  request('/api/checkpoints/' + seq + '/files/' + encodeURIComponent(id), {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, content, revision, permissions }),
  });
export const updateCheckpointFilePin = (seq, id, pinned, revision) =>
  request('/api/checkpoints/' + seq + '/files/' + encodeURIComponent(id) + '/pin', {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pinned, revision }),
  });
export const deleteCheckpointFile = (seq, id, revision) =>
  request('/api/checkpoints/' + seq + '/files/' + encodeURIComponent(id) + '?revision=' + revision, {
    method: 'DELETE',
  });

export const fetchWorkspaces = () => request('/api/workspaces');
export const discardWorkspace = (id) => request('/api/workspaces/' + encodeURIComponent(id), { method: 'DELETE' });

// Arrange checkpoint ancestry and protected live workspace leaves from top to bottom.
export function layoutCheckpointTree(checkpoints, workspaces = []) {
  const nodeWidth = 180, nodeHeight = 78, gap = 36, rowGap = 72, padding = 36;
  const byId = new Map(checkpoints.map(checkpoint => [checkpoint.seq, {
    id: checkpoint.seq, kind: 'checkpoint', checkpoint,
  }]));
  const children = new Map([...byId.keys()].map(id => [id, []]));
  const roots = [];
  for (const checkpoint of checkpoints) {
    const parent = checkpoint.parent_seq ?? checkpoint.data?.parent_seq;
    if (parent == null || parent === 0) {
      roots.push(checkpoint.seq);
      continue;
    }
    if (!byId.has(parent) || parent >= checkpoint.seq) throw new Error('检查点父节点无效: #' + checkpoint.seq);
    children.get(parent).push(checkpoint.seq);
  }
  for (const list of children.values()) list.sort((a, b) => a - b);
  roots.sort((a, b) => a - b);

  // A separate identity prevents a workspace ID from ever aliasing a checkpoint seq.
  const sortedWorkspaces = [...workspaces].sort((a, b) =>
    String(a.created_at || '').localeCompare(String(b.created_at || ''))
    || a.workspace_id.localeCompare(b.workspace_id));
  for (const workspace of sortedWorkspaces) {
    const id = 'workspace:' + workspace.workspace_id;
    const parent = workspace.head_seq;
    byId.set(id, {id, kind: 'workspace', workspace});
    children.set(id, []);
    if (parent == null || parent === 0) roots.push(id);
    else {
      if (!byId.has(parent)) throw new Error('Workspace 父检查点无效: ' + workspace.workspace_id);
      children.get(parent).push(id);
    }
  }

  const order = [], stack = [...roots].reverse();
  while (stack.length) {
    const id = stack.pop();
    order.push(id);
    stack.push(...[...children.get(id)].reverse());
  }
  const widths = new Map();
  for (const id of [...order].reverse()) {
    const list = children.get(id);
    widths.set(id, Math.max(nodeWidth, list.reduce((sum, child) => sum + widths.get(child), 0) + Math.max(0, list.length - 1) * gap));
  }

  const positions = new Map(), pending = [];
  let rootLeft = padding;
  for (const id of roots) {
    pending.push({id, left: rootLeft, depth: 0});
    rootLeft += widths.get(id) + gap;
  }
  let height = byId.size ? padding * 2 + nodeHeight : 0;
  while (pending.length) {
    const {id, left, depth} = pending.pop();
    const x = left + (widths.get(id) - nodeWidth) / 2;
    const y = padding + depth * (nodeHeight + rowGap);
    positions.set(id, {...byId.get(id), x, y, width: nodeWidth, height: nodeHeight});
    height = Math.max(height, y + nodeHeight + padding);
    let childLeft = left;
    for (const child of children.get(id)) {
      pending.push({id: child, left: childLeft, depth: depth + 1});
      childLeft += widths.get(child) + gap;
    }
  }
  const edges = [];
  for (const [parent, list] of children) for (const child of list) edges.push({parent, child});
  return {nodes: [...positions.values()], edges, width: byId.size ? rootLeft - gap + padding : 0, height};
}

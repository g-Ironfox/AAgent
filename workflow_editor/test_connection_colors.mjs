import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { createWorkflowEditor } from './static/workflow/editor.js';
import { portsForNode } from './static/workflow/domain/node-contract.js';
import { state } from './static/workflow/domain/serialization.js';

test('interface contract swatches use the current built-in type color classes', () => {
  const styles = readFileSync(new URL('./static/css/workflow/inspector.css', import.meta.url), 'utf8');
  const metadataStyles = readFileSync(new URL('./static/css/workflow/layout.css', import.meta.url), 'utf8');
  const rules = [...styles.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selectors, declarations]) => ({
    selectors: selectors.split(',').map((selector) => selector.trim()),
    declarations,
  }));
  const metadataRules = [...metadataStyles.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selectors, declarations]) => ({
    selectors: selectors.split(',').map((selector) => selector.trim()),
    declarations,
  }));
  for (const [type, color] of [
    ['control', 'var(--green)'],
    ['String', 'var(--blue)'],
    ['Int', '#147d78'],
    ['Map<String>', '#46713f'],
    ['List<String>', 'var(--workflow-list-content)'],
    ['List<Int>', '#147d78'],
  ]) {
    const rule = rules.find((item) => item.selectors.includes(`.port-swatch[data-port-type="${type}"]`));
    assert.ok(rule, `${type} swatch rule exists`);
    assert.ok(rule.declarations.includes(`background:${color};`), `${type} swatch uses its type color`);
    const metadataRule = metadataRules.find((item) => item.selectors.includes(`.metadata-port-swatch[data-port-type="${type}"]`));
    if (type !== 'control') {
      assert.ok(metadataRule, `${type} metadata swatch rule exists`);
      assert.ok(metadataRule.declarations.includes(`background:${color};`), `${type} metadata swatch uses its type color`);
    }
  }
});

test('canvas legend uses collection type notation and includes List<Int>', () => {
  const html = readFileSync(new URL('./static/workflow_edit.html', import.meta.url), 'utf8');
  const legend = html.match(/<div id="canvasLegend"[\s\S]*?<\/div>/)?.[0];
  assert.ok(legend, 'canvas type legend exists');
  assert.match(legend, /Map&lt;String&gt;/);
  assert.match(legend, /List&lt;String&gt;/);
  assert.match(legend, /List&lt;Int&gt;/);
  assert.match(legend, /<i class="list-int-dot"><\/i>List&lt;Int&gt;/);
  assert.doesNotMatch(legend, /MAP-STRING|LIST-STRING|LIST-INT/);
  const styles = readFileSync(new URL('./static/css/workflow/canvas.css', import.meta.url), 'utf8');
  assert.match(styles, /\.list-int-dot\s*\{\s*background:#147d78;\s*\}/);
});

test('built-in connection lines and port dots use matching type colors', () => {
  const styles = readFileSync(new URL('./static/css/workflow/canvas.css', import.meta.url), 'utf8');
  const rules = [...styles.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selectors, declarations]) => ({
    selectors: selectors.split(',').map((selector) => selector.trim()),
    declarations,
  }));
  for (const [type, color] of [
    ['control', 'var(--green)'],
    ['String', 'var(--blue)'],
    ['Int', '#147d78'],
    ['Map<String>', '#46713f'],
    ['List<String>', 'var(--workflow-list-content)'],
    ['List<Int>', '#147d78'],
  ]) {
    const lineRule = rules.find((item) => item.selectors.includes(`.connection-path[data-connection-type="${type}"]`));
    assert.ok(lineRule, `${type} connection rule exists`);
    assert.ok(lineRule.declarations.includes(`stroke:${color};`), `${type} connection uses its type color`);
    const portRule = rules.find((item) => item.selectors.includes(`.node-port[data-port-type="${type}"]`));
    assert.ok(portRule, `${type} port rule exists`);
    assert.ok(portRule.declarations.includes(`background:${color};`), `${type} port uses its connection color`);
  }
});

test('editor renders Struct and list connections with independent colors and legacy fallback', () => {
  const previousDocument = globalThis.document;
  const previousMetadata = state.metadata;
  const previousConnections = state.connections;
  const rules = [];
  const sheet = {
    cssRules: rules,
    insertRule(selector, index) {
      const declarations = new Map();
      rules.splice(index, 0, { selector, declarations, style: {
        set cssText(value) { if (value === '') declarations.clear(); },
        setProperty(name, value) { declarations.set(name, value); },
      } });
      return index;
    },
  };
  const rect = () => ({ left: 0, top: 0, width: 12, height: 12 });
  const connection = { id: 'colored-edge', fromId: 'source', fromPortId: 'out', toId: 'target', toPortId: 'in', type: 'struct:Profile' };
  const nodes = [['source', 'out', 'output'], ['target', 'in', 'input']].map(([nodeId, portId, direction]) => ({
    dataset: { nodeId },
    querySelectorAll: () => [{ dataset: { portId, portDirection: direction, portType: connection.type }, getBoundingClientRect: rect }],
  }));
  let paths = [];
  globalThis.document = {
    styleSheets: [sheet], querySelectorAll: () => [{ href: '/css/workflow.css', sheet }], addEventListener() {},
    createElementNS() {
      const element = { setAttribute() {}, classes: [] };
      element.classList = { add: (name) => element.classes.push(name) };
      return element;
    },
  };
  const elements = {
    canvas: { addEventListener() {}, getBoundingClientRect: rect, scrollLeft: 0, scrollTop: 0, clientWidth: 500, clientHeight: 400 },
    nodeLayer: { querySelectorAll: () => nodes, scrollWidth: 500, scrollHeight: 400 },
    connectionLayer: { setAttribute() {}, replaceChildren(...children) { paths = children; } },
    connectionCount: {},
  };
  try {
    state.metadata = { structs: [{ id: 'Profile', color: '#3A7D68', list_color: '#3976A8' }] };
    state.connections = [connection];
    const editor = createWorkflowEditor(elements, () => {});
    const assertColor = (expected) => {
      editor.editorState.connectionDrag = {
        type: connection.type, anchorNodeId: 'source', anchorPortId: 'out', anchorDirection: 'output', pointer: { x: 100, y: 100 },
      };
      editor.renderConnections();
      assert.equal(paths.length, 2);
      for (const path of paths) {
        assert.equal(path.classes.length, 1);
        const className = path.classes[0];
        const rule = rules.find((item) => item.selector.startsWith(`.${className}.${className} `));
        assert.equal(rule.declarations.get('--connection-color'), expected);
      }
    };
    assertColor('#3A7D68');
    connection.type = 'list-struct:Profile';
    assertColor('#3976A8');
    state.metadata.structs[0].list_color = '#D97706';
    assertColor('#D97706');
    delete state.metadata.structs[0].list_color;
    assertColor('#3A7D68');
  } finally {
    if (previousDocument === undefined) delete globalThis.document;
    else globalThis.document = previousDocument;
    state.metadata = previousMetadata;
    state.connections = previousConnections;
  }
});

test('List append Struct item and list ports use their declared colors', () => {
  for (const listColor of ['#3976A8', undefined]) {
    const definition = { id: 'profile', color: '#3A7D68', list_color: listColor };
    const ports = portsForNode({ type: 'list_append', item_type: 'struct:profile', _structs: [definition] });
    assert.equal(ports.find((port) => port.id === 'item-in').color, definition.color);
    for (const id of ['list-in', 'list-out']) {
      assert.equal(ports.find((port) => port.id === id).color, listColor || definition.color, id);
    }
  }
});

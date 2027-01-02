import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const MANIFEST_PATH = path.join(ROOT, 'rocko-app.json');
const PACKS_PATH = path.join(ROOT, 'rocko-packs.json');
const UI_DIR = path.join(ROOT, 'ui');

test('rocko-app.json manifest contract, version, requirements, and <=60 KB budget', () => {
  const raw = fs.readFileSync(MANIFEST_PATH);
  assert.ok(raw.length <= 60000, `Manifest exceeds 60,000 B budget (${raw.length} bytes)`);
  const manifest = JSON.parse(raw.toString('utf-8'));
  assert.equal(manifest.app_id, 'rocko-cad-studio');
  assert.equal(manifest.version, '0.5.0');
  assert.deepEqual(manifest.python.requirements, []);
  assert.equal(manifest.python.allow_source_builds, false);
  assert.equal(manifest.resources.gpu, false);
  assert.equal(manifest.tools.length, 23);

  const packs = JSON.parse(fs.readFileSync(PACKS_PATH, 'utf-8'));
  assert.equal(packs.host_app_id, 'rocko-cad-studio');
  assert.equal(packs.packs.length, 7);
});

test('ui/index.html enforces strict offline CSP with zero inline scripts/styles/handlers', () => {
  const html = fs.readFileSync(path.join(UI_DIR, 'index.html'), 'utf-8');
  assert.match(html, /http-equiv="Content-Security-Policy"/i);
  assert.match(html, /default-src 'none'/);
  assert.match(html, /script-src 'self'/);
  assert.match(html, /style-src 'self'/);
  assert.match(html, /connect-src 'none'/);
  assert.doesNotMatch(html, /unsafe-inline|unsafe-eval/i);
  assert.doesNotMatch(html, /<style\b/i);
  assert.doesNotMatch(html, /<script(?![^>]*\bsrc=)/i);
  assert.doesNotMatch(html, /\bstyle\s*=/i);
  assert.doesNotMatch(html, /\bon[a-z]+\s*=/i);
  assert.doesNotMatch(html, /https?:\/\//i);
  assert.match(html, /v0\.5\.0/);
  // Pro UI panels present
  for (const id of [
    'feature-rollback-slider',
    'btn-toggle-section',
    'btn-toggle-caliper',
    'btn-constraint-solve',
    'asm-interference-badge',
    'btn-drawing-export',
    'btn-slice-execute',
    'gcode-layer-slider',
    'packs-readiness-list',
  ]) {
    assert.ok(html.includes(`id="${id}"`), `Missing Pro UI element #${id}`);
  }
});

test('ui JS/CSS assets pass syntax check and avoid unsafe sinks or CDN URLs', () => {
  const forbidden = ['innerHTML', 'outerHTML', 'document.write', 'eval(', 'new Function', 'fetch(', 'XMLHttpRequest', 'http://', 'https://'];
  for (const name of fs.readdirSync(UI_DIR)) {
    const full = path.join(UI_DIR, name);
    if (!fs.statSync(full).isFile()) continue;
    const text = fs.readFileSync(full, 'utf-8');
    for (const token of forbidden) {
      assert.equal(text.includes(token), false, `${name} must not contain ${token}`);
    }
    if (name.endsWith('.js')) {
      execFileSync(process.execPath, ['--check', full], { stdio: 'pipe' });
    }
  }
});

test('ui/app.js focus-aware non-sticky coalesced live-sync and dirty-edit preservation', async () => {
  const appSource = fs.readFileSync(path.join(UI_DIR, 'app.js'), 'utf-8');
  assert.match(appSource, /onState:\s*\(msg\)\s*=>/);
  assert.match(appSource, /scheduleHostStateRefresh/);
  assert.match(appSource, /shouldDeferLiveSync/);
  assert.match(appSource, /isEditableControlFocused/);
  assert.match(appSource, /doc\.hasFocus\(\)/);
  assert.match(appSource, /lastHostStateRevision/);
  assert.match(appSource, /autoFit:\s*switchingPart/);
  assert.match(
    appSource,
    /state\.stateRefreshInFlight\s*=\s*false;\s*if\s*\(state\.pendingStateRefresh\)\s*\{\s*maybeFlushDeferredStateSync\(\);/
  );
  assert.match(appSource, /function clearPendingStateSync\(\)/);
  assert.match(appSource, /btnPartReload\?\.addEventListener\('click',\s*\(\)\s*=>\s*\{\s*clearPendingStateSync\(\);/);
  assert.match(appSource, /if\s*\(chosen\)\s*\{\s*clearPendingStateSync\(\);\s*loadPart\(chosen\);/);

  const mod = await import('../ui/app.js');
  assert.equal(mod.TOOL_NAMES.length, 23);
  assert.equal(
    mod.sha256Hex('abc'),
    'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
  );
  const rt = mod.normalizeRuntimePayload({});
  assert.equal(rt.version, '0.5.0');
  assert.equal(rt.packs.length, 7);
  const norm = mod.normalizePartPayload({ part_id: 'p1', template: 'spacer_ring', revision: 2 });
  assert.equal(norm.partId, 'p1');
  assert.equal(norm.revision, 2);

  // Live behavior harness for focus-aware non-sticky coalesced sync
  const makeNode = (tag, id = '') => ({
    tagName: tag.toUpperCase(),
    id,
    value: '',
    textContent: '',
    className: '',
    dataset: {},
    classList: { toggle: () => {} },
    addEventListener: () => {},
    setAttribute: () => {},
    replaceChildren: () => {},
    contains: () => false,
    getBoundingClientRect: () => ({ width: 320, height: 200, left: 0, top: 0 }),
    getContext: () => null,
  });
  const editorNode = makeNode('textarea', 'cadquery-editor');
  const elements = new Map([['cadquery-editor', editorNode]]);
  let hasFocusFlag = true;
  const mockDoc = {
    documentElement: { dataset: {} },
    body: { dataset: {} },
    activeElement: editorNode,
    hasFocus: () => hasFocusFlag,
    getElementById: (id) => elements.get(id) || null,
    createElement: (tag) => makeNode(tag),
    createTextNode: (t) => ({ textContent: t }),
    querySelectorAll: () => [],
    addEventListener: () => {},
  };
  const mockWin = {
    parent: null,
    addEventListener: () => {},
    removeEventListener: () => {},
  };

  const app = mod.createCadStudioApp(mockDoc, mockWin);
  // 1. Focused editor blocks live sync while user is actively focused.
  hasFocusFlag = true;
  assert.equal(app.isEditableControlFocused(), true);
  assert.equal(app.shouldDeferLiveSync(), true);

  // 2. Unfocused iframe/window with clean editor MUST NOT permanently block sync!
  hasFocusFlag = false;
  assert.equal(app.isEditableControlFocused(), false);
  assert.equal(app.shouldDeferLiveSync(), false);

  // 3. Unsaved dirty edit MUST still be protected even when unfocused!
  editorNode.value = `${app.state.savedScript}\n# local unsaved edit`;
  assert.equal(app.shouldDeferLiveSync(), true);
  editorNode.value = app.state.savedScript;
  assert.equal(app.shouldDeferLiveSync(), false);

  // 4. Coalescing bursts: rapid notifications share a single timer and deduplicate revisions.
  app.scheduleHostStateRefresh({ state_revision: 10 });
  const firstTimer = app.state.stateRefreshTimer;
  app.scheduleHostStateRefresh({ state_revision: 11 });
  app.scheduleHostStateRefresh({ state_revision: 11 }); // duplicate ignored
  assert.equal(app.state.lastHostStateRevision, 11);
  assert.ok(firstTimer !== null);
  clearTimeout(app.state.stateRefreshTimer);
  app.bridge.disconnect();
});

test('ui/app.js H15 async race guard, H16 unsaved edit preservation, and M17 section/caliper lifecycle', async () => {
  const mod = await import('../ui/app.js');
  const vpMod = await import('../ui/viewport3d.js');

  const makeNode = (tag, id = '') => ({
    tagName: tag.toUpperCase(),
    id,
    value: '',
    textContent: '',
    className: '',
    dataset: {},
    classList: { toggle: () => {} },
    addEventListener: () => {},
    setAttribute: () => {},
    replaceChildren: () => {},
    contains: () => false,
    getBoundingClientRect: () => ({ width: 320, height: 200, left: 0, top: 0 }),
    getContext: () => null,
  });
  const editorNode = makeNode('textarea', 'cadquery-editor');
  const elements = new Map([['cadquery-editor', editorNode]]);
  const listeners = new Map();
  let pendingInvokes = [];
  const mockWin = {
    parent: {
      postMessage: (msg) => {
        if (msg?.type === 'app.invoke') {
          pendingInvokes.push(msg);
        }
      },
    },
    addEventListener: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    removeEventListener: () => {},
  };
  const dispatchMsg = (data) => {
    for (const fn of listeners.get('message') || []) {
      fn({ data, source: mockWin.parent });
    }
  };
  const mockDoc = {
    documentElement: { dataset: {} },
    body: { dataset: {} },
    activeElement: null,
    hasFocus: () => false,
    getElementById: (id) => elements.get(id) || null,
    createElement: (tag) => makeNode(tag),
    createTextNode: (t) => ({ textContent: t }),
    querySelectorAll: () => [],
    addEventListener: () => {},
  };

  const app = mod.createCadStudioApp(mockDoc, mockWin);
  try {
    // Handshake host.init so bridge is connected
    dispatchMsg({ protocol: 'rocko-app-bridge', version: 1, type: 'host.init', app_id: 'rocko-cad-studio', session_nonce: 'n1' });
    // Settle bootstrap read-only calls that fired on host.init
    await new Promise((r) => setTimeout(r, 10));
    for (const m of pendingInvokes.splice(0)) {
      dispatchMsg({ protocol: 'rocko-app-bridge', version: 1, type: 'host.invoke.result', app_id: 'rocko-cad-studio', session_nonce: 'n1', request_id: m.request_id, ok: true, result: { ok: true, parts: [] } });
    }
    await new Promise((r) => setTimeout(r, 10));
    pendingInvokes.splice(0);

    // H15: Start loading part A, then load part B, deliver B first, then stale A -> active part MUST stay B!
    const loadA = app.loadPart('part_a');
    const reqA = pendingInvokes.find((m) => m.tool === 'part_get' && m.arguments.part_id === 'part_a');
    const loadB = app.loadPart('part_b');
    const reqB = pendingInvokes.find((m) => m.tool === 'part_get' && m.arguments.part_id === 'part_b');
    assert.ok(reqA && reqB, 'Expected both part_get requests');

    dispatchMsg({
      protocol: 'rocko-app-bridge', version: 1, type: 'host.invoke.result', app_id: 'rocko-cad-studio', session_nonce: 'n1',
      request_id: reqB.request_id, ok: true,
      result: { ok: true, part: { part_id: 'part_b', name: 'Part B', template: 'spacer_ring', revision: 3, params: { outer_diameter: 24, inner_diameter: 10, height: 6 }, script: 'result = 2' } },
    });
    await loadB;
    assert.equal(app.state.partId, 'part_b');

    // Now deliver stale response for A
    dispatchMsg({
      protocol: 'rocko-app-bridge', version: 1, type: 'host.invoke.result', app_id: 'rocko-cad-studio', session_nonce: 'n1',
      request_id: reqA.request_id, ok: true,
      result: { ok: true, part: { part_id: 'part_a', name: 'Part A', template: 'enclosure', revision: 1, params: { width: 80, depth: 55, height: 30, wall_thickness: 2.4 }, script: 'result = 1' } },
    });
    await loadA;
    assert.equal(app.state.partId, 'part_b', 'Stale loadPart response overwrote newer selection!');

    // H16: Unsaved local script edits MUST survive applyParameters()!
    pendingInvokes.splice(0);
    editorNode.value = '# My unsaved custom CadQuery edit\nresult = 99\n';
    app.state.workingParams.height = 12;
    const applyP = app.applyParameters();
    await new Promise((r) => setTimeout(r, 0));
    const reqUpd = pendingInvokes.find((m) => m.tool === 'param_update');
    assert.ok(reqUpd, 'Expected param_update invocation');
    dispatchMsg({
      protocol: 'rocko-app-bridge', version: 1, type: 'host.invoke.result', app_id: 'rocko-cad-studio', session_nonce: 'n1',
      request_id: reqUpd.request_id, ok: true,
      result: { ok: true, part: { part_id: 'part_b', name: 'Part B', template: 'spacer_ring', revision: 4, params: { outer_diameter: 24, inner_diameter: 10, height: 12 }, script: '# server regenerated script' } },
    });
    // Settle follow-up printability/bom calls cleanly
    for (let i = 0; i < 4; i += 1) {
      await new Promise((r) => setTimeout(r, 10));
      for (const m of pendingInvokes.splice(0)) {
        if (m.request_id !== reqUpd.request_id) {
          dispatchMsg({ protocol: 'rocko-app-bridge', version: 1, type: 'host.invoke.result', app_id: 'rocko-cad-studio', session_nonce: 'n1', request_id: m.request_id, ok: true, result: { ok: true } });
        }
      }
    }
    await applyP;
    assert.equal(editorNode.value, '# My unsaved custom CadQuery edit\nresult = 99\n', 'applyParameters destroyed unsaved script!');

    // M17: Viewport caliper resets on section plane hiding endpoint and on mesh bounds change
    const vp = new vpMod.CadViewport3D(null);
    vp.setMesh(vpMod.buildParametricMesh('spacer_ring', { outer_diameter: 24, inner_diameter: 10, height: 10 }), true);
    vp.setOverlay('caliper', true);
    assert.equal(vp.caliperPoints.length, 2);
    vp.setSectionPlane(true, 0.3); // sectionZ = 3.0 mm, hides max Z=10 endpoint
    assert.equal(vp.caliperPoints.length, 0, 'Caliper retained hidden point above section plane!');
  } finally {
    app.bridge.disconnect();
  }
});

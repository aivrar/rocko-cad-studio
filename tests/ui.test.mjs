import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const MANIFEST_PATH = path.join(ROOT, 'rocko-app.json');
const UI_DIR = path.join(ROOT, 'ui');

test('rocko-app.json manifest contract, version, requirements, and 64 KiB cap', () => {
  const raw = fs.readFileSync(MANIFEST_PATH);
  assert.ok(raw.length <= 65536, `Manifest exceeds 64 KiB cap (${raw.length} bytes)`);
  const manifest = JSON.parse(raw.toString('utf-8'));
  assert.equal(manifest.app_id, 'rocko-cad-studio');
  assert.equal(manifest.version, '0.3.6');
  assert.deepEqual(manifest.python.requirements, []);
  assert.equal(manifest.python.allow_source_builds, false);
  assert.equal(manifest.tools.length, 16);
});

test('ui/index.html enforces strict offline CSP with zero inline scripts/styles/handlers', () => {
  const html = fs.readFileSync(path.join(UI_DIR, 'index.html'), 'utf-8');
  assert.match(html, /http-equiv="Content-Security-Policy"/i);
  assert.match(html, /default-src 'none'/);
  assert.match(html, /script-src 'self'/);
  assert.match(html, /style-src 'self'/);
  assert.doesNotMatch(html, /unsafe-inline|unsafe-eval/i);
  assert.doesNotMatch(html, /<style\b/i);
  assert.doesNotMatch(html, /<script(?![^>]*\bsrc=)/i);
  assert.doesNotMatch(html, /\bstyle\s*=/i);
  assert.doesNotMatch(html, /\bon[a-z]+\s*=/i);
  assert.doesNotMatch(html, /https?:\/\//i);
  assert.match(html, /v0\.3\.6/);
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

test('ui/app.js live-sync guards dirty edits/camera, drains queued refreshes, and clears stale targets', async () => {
  const appSource = fs.readFileSync(path.join(UI_DIR, 'app.js'), 'utf-8');
  assert.match(appSource, /onState:\s*\(msg\)\s*=>/);
  assert.match(appSource, /scheduleHostStateRefresh/);
  assert.match(appSource, /shouldDeferLiveSync/);
  assert.match(appSource, /lastHostStateRevision/);
  assert.match(appSource, /autoFit:\s*switchingPart/);
  // Blocking 1: mid-refresh queued updates drain cleanly in finally.
  assert.match(
    appSource,
    /state\.stateRefreshInFlight\s*=\s*false;\s*if\s*\(state\.pendingStateRefresh\)\s*\{\s*maybeFlushDeferredStateSync\(\);/
  );
  // Blocking 2a: explicit Reload or part selection clears pendingStateRefresh & pendingStatePartId.
  assert.match(appSource, /function clearPendingStateSync\(\)/);
  assert.match(appSource, /btnPartReload\?\.addEventListener\('click',\s*\(\)\s*=>\s*\{\s*clearPendingStateSync\(\);/);
  assert.match(appSource, /if\s*\(chosen\)\s*\{\s*clearPendingStateSync\(\);\s*loadPart\(chosen\);/);
  // Blocking 2b: shouldDeferLiveSync ALWAYS protects unsaved edits regardless of targetPartId.
  const deferBlockMatch = appSource.match(/function shouldDeferLiveSync\([^)]*\)\s*\{([\s\S]*?)\n  \}/);
  assert.ok(deferBlockMatch, 'shouldDeferLiveSync definition missing');
  const deferBody = deferBlockMatch[1];
  assert.doesNotMatch(deferBody, /targetPartId\s*===\s*state\.partId/);
  assert.match(deferBody, /if\s*\(isScriptDirty\(\)\)\s*return true;/);
  assert.match(deferBody, /if\s*\(hasUnsavedParams\(\)\)\s*return true;/);

  const mod = await import('../ui/app.js');
  assert.equal(mod.TOOL_NAMES.length, 16);
  assert.equal(
    mod.sha256Hex('abc'),
    'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
  );
  const rt = mod.normalizeRuntimePayload({});
  assert.equal(rt.version, '0.3.6');
  const norm = mod.normalizePartPayload({ part_id: 'p1', template: 'spacer_ring', revision: 2 });
  assert.equal(norm.partId, 'p1');
  assert.equal(norm.revision, 2);
});

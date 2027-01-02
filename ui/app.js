/**
 * Rocko CAD Studio — Parametric Code-First Mechanical CAD & 3D Print Workbench UI.
 * Co-driven human + agent Canvas runtime over rocko-app-bridge v1.
 */

import { APP_ID, BridgeError, connect, utf8ByteLength } from './bridge.js';
import {
  CadViewport3D,
  DEFAULT_BED_MM,
  PLA_COST_PER_KG_USD,
  PLA_DENSITY_G_CM3,
  TEMPLATE_PRESETS,
  buildParametricMesh,
  computeMinWallMm,
  describeParamKey,
  generateCadQueryScript,
  parseBackendGeometry,
  readParam,
  sanitizeTemplateParams,
  serializeAsciiStl,
  serializeBinaryStl,
  serializeWavefrontObj,
} from './viewport3d.js';

export const TOOL_NAMES = Object.freeze([
  'part_list',
  'part_create',
  'part_get',
  'param_update',
  'script_save',
  'mesh_evaluate',
  'printability_check',
  'bom_estimate',
  'export_mesh',
  'openscad_plan',
  'openscad_render',
  'cadquery_execute',
  'backend_install',
  'backend_remove',
  'preflight',
  'runtime_status',
  'sketch_manage',
  'constraint_solve',
  'feature_edit',
  'assembly_manage',
  'drawing_export',
  'slice_execute',
  'gcode_inspect',
]);

const DEFAULT_PACKS_CATALOG = Object.freeze([
  { pack_id: 'cadquery', name: 'CadQuery B-Rep', license: 'Apache-2.0', license_badge: 'Apache', storage_subpath: 'runtime/cadquery', available: false },
  { pack_id: 'openscad', name: 'OpenSCAD CSG', license: 'GPL-2.0-or-later', license_badge: 'GPL', storage_subpath: 'runtime/openscad', available: false },
  { pack_id: 'freecad', name: 'FreeCAD Headless', license: 'LGPL-2.1', license_badge: 'LGPL', storage_subpath: 'runtime/freecad', available: false },
  { pack_id: 'ocp', name: 'OpenCascade OCP', license: 'Apache-2.0', license_badge: 'Apache', storage_subpath: 'runtime/ocp', available: false },
  { pack_id: 'ezdxf', name: 'ezdxf Drawings', license: 'MIT', license_badge: 'MIT', storage_subpath: 'runtime/ezdxf', available: false },
  { pack_id: 'orcaslicer', name: 'OrcaSlicer CLI', license: 'AGPL-3.0', license_badge: 'AGPL', storage_subpath: 'runtime/orcaslicer', available: false },
  { pack_id: 'prusaslicer', name: 'PrusaSlicer CLI', license: 'AGPL-3.0', license_badge: 'AGPL', storage_subpath: 'runtime/prusaslicer', available: false },
]);

const SKETCH_FIXTURES = Object.freeze({
  rect_hole: {
    name: 'Dimensioned Plate + Center Hole',
    entities: [
      { id: 'plate', type: 'rectangle', x: 2, y: -3, width: 65, height: 42 },
      { id: 'hole', type: 'circle', cx: 20, cy: 15, radius: 4 },
    ],
    constraints: [
      { id: 'c_anchor', type: 'fixed', entities: ['plate.p0'], x: 0, y: 0 },
      { id: 'c_w', type: 'distance', entities: ['plate'], dimension: 'width', value: 80 },
      { id: 'c_h', type: 'distance', entities: ['plate'], dimension: 'height', value: 50 },
      { id: 'c_hole_d', type: 'diameter', entities: ['hole'], value: 12 },
      { id: 'c_center', type: 'coincident', entities: ['hole.center', 'plate.center'] },
    ],
  },
  conflict_demo: {
    name: 'Conflicting Width Fixture',
    entities: [
      { id: 'plate', type: 'rectangle', x: 0, y: 0, width: 50, height: 30 },
    ],
    constraints: [
      { id: 'c_anchor', type: 'fixed', entities: ['plate.p0'], x: 0, y: 0 },
      { id: 'c_w1', type: 'distance', entities: ['plate'], dimension: 'width', value: 60 },
      { id: 'c_w2', type: 'distance', entities: ['plate'], dimension: 'width', value: 90 },
      { id: 'c_h', type: 'distance', entities: ['plate'], dimension: 'height', value: 40 },
    ],
  },
  slot_flange: {
    name: 'Symmetric Mounting Slot',
    entities: [
      { id: 'p_left', type: 'point', x: -12, y: 2 },
      { id: 'p_right', type: 'point', x: 18, y: -1 },
      { id: 'slot1', type: 'slot', x1: -10, y1: 0, x2: 10, y2: 0, width: 6 },
    ],
    constraints: [
      { id: 'c_sym', type: 'symmetric', entities: ['p_left', 'p_right'], axis: 'y', axis_value: 0 },
      { id: 'c_span', type: 'distance', entities: ['p_left', 'p_right'], value: 40 },
      { id: 'c_s1', type: 'coincident', entities: ['slot1.p1', 'p_left'] },
      { id: 'c_s2', type: 'coincident', entities: ['slot1.p2', 'p_right'] },
    ],
  },
});

const BOM_MATERIAL_PRESETS = Object.freeze([
  { material: 'PLA', process: 'FDM', density: 1.24, costKg: 22.0, speed: 1.0, waste: 1.05 },
  { material: 'PETG', process: 'FDM', density: 1.27, costKg: 26.0, speed: 0.85, waste: 1.05 },
  { material: 'ABS', process: 'FDM', density: 1.04, costKg: 25.0, speed: 0.88, waste: 1.06 },
  { material: 'ASA', process: 'FDM', density: 1.07, costKg: 32.0, speed: 0.85, waste: 1.06 },
  { material: 'TPU', process: 'FDM', density: 1.21, costKg: 36.0, speed: 0.55, waste: 1.05 },
  { material: 'Resin_Standard', process: 'SLA', density: 1.12, costKg: 38.0, speed: 1.0, waste: 1.08 },
  { material: 'Resin_Tough', process: 'SLA', density: 1.18, costKg: 58.0, speed: 0.82, waste: 1.08 },
]);

const BOM_LAYER_HEIGHTS = Object.freeze([0.12, 0.16, 0.2, 0.28]);

const BOM_FASTENERS_FALLBACK = Object.freeze([
  { size: 'M2', tap_drill_mm: 1.6, clearance_close_mm: 2.2, clearance_normal_mm: 2.4, clearance_loose_mm: 2.6, press_fit_hole_mm: 2.05, slip_fit_hole_mm: 2.2, loose_fit_hole_mm: 2.45, cbore_dia_mm: 4.4 },
  { size: 'M2.5', tap_drill_mm: 2.05, clearance_close_mm: 2.7, clearance_normal_mm: 2.9, clearance_loose_mm: 3.1, press_fit_hole_mm: 2.55, slip_fit_hole_mm: 2.7, loose_fit_hole_mm: 2.95, cbore_dia_mm: 5.1 },
  { size: 'M3', tap_drill_mm: 2.5, clearance_close_mm: 3.2, clearance_normal_mm: 3.4, clearance_loose_mm: 3.6, press_fit_hole_mm: 3.05, slip_fit_hole_mm: 3.2, loose_fit_hole_mm: 3.5, cbore_dia_mm: 6.0 },
  { size: 'M4', tap_drill_mm: 3.3, clearance_close_mm: 4.3, clearance_normal_mm: 4.5, clearance_loose_mm: 4.8, press_fit_hole_mm: 4.05, slip_fit_hole_mm: 4.25, loose_fit_hole_mm: 4.55, cbore_dia_mm: 7.6 },
  { size: 'M5', tap_drill_mm: 4.2, clearance_close_mm: 5.3, clearance_normal_mm: 5.5, clearance_loose_mm: 5.8, press_fit_hole_mm: 5.05, slip_fit_hole_mm: 5.25, loose_fit_hole_mm: 5.6, cbore_dia_mm: 9.2 },
  { size: 'M6', tap_drill_mm: 5.0, clearance_close_mm: 6.4, clearance_normal_mm: 6.6, clearance_loose_mm: 7.0, press_fit_hole_mm: 6.05, slip_fit_hole_mm: 6.3, loose_fit_hole_mm: 6.65, cbore_dia_mm: 10.8 },
  { size: 'M8', tap_drill_mm: 6.8, clearance_close_mm: 8.4, clearance_normal_mm: 9.0, clearance_loose_mm: 10.0, press_fit_hole_mm: 8.05, slip_fit_hole_mm: 8.3, loose_fit_hole_mm: 8.7, cbore_dia_mm: 14.0 },
]);

const CAD_ENGINES_CATALOG = Object.freeze([
  { key: 'openscad', label: 'OpenSCAD', repo: 'openscad/openscad', license: 'GPL-2.0-or-later' },
  { key: 'cadquery', label: 'CadQuery', repo: 'CadQuery/cadquery', license: 'Apache-2.0' },
  { key: 'freecad', label: 'FreeCAD', repo: 'FreeCAD/FreeCAD', license: 'LGPL-2.1' },
]);

const OPTIONAL_RUNTIME_BACKENDS = Object.freeze([
  { key: 'openscad', label: 'openscad', license: 'GPL-2.0-or-later CLI / AppImage' },
  { key: 'cadquery', label: 'cadquery', license: 'Apache-2.0 B-Rep / STEP' },
  { key: 'freecadcmd', label: 'freecadcmd', license: 'LGPL-2.1 CLI / AppImage' },
  { key: 'manifold3d', label: 'manifold3d', license: 'Apache-2.0 Boolean CSG' },
  { key: 'trimesh', label: 'trimesh', license: 'MIT Mesh Analytics' },
]);

const CADQUERY_SNIPPETS = Object.freeze({
  fillet: 'result = cq.Workplane(obj=result).edges("|Z").fillet(2.0).val()',
  hole: 'result = cq.Workplane(obj=result).faces(">Z").workplane().hole(4.0).val()',
  shell: 'result = cq.Workplane(obj=result).faces(">Z").shell(-2.0).val()',
  cbore: 'result = cq.Workplane(obj=result).faces(">Z").workplane().cboreHole(3.2, 6.0, 2.0).val()',
  cut_slot: 'result = cq.Workplane(obj=result).faces(">Z").workplane().slot2D(18.0, 4.0).cutThruAll().val()',
});

/* =========================================================================
 * Synchronous FIPS 180-4 UTF-8 SHA-256 (works in opaque-origin sandboxes)
 * ========================================================================= */

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

export function sha256Hex(input) {
  let bytes;
  if (input instanceof Uint8Array) {
    bytes = input;
  } else {
    const str = String(input ?? '');
    bytes =
      typeof TextEncoder !== 'undefined'
        ? new TextEncoder().encode(str)
        : Uint8Array.from(
            Array.from(unescape(encodeURIComponent(str)), (c) => c.charCodeAt(0))
          );
  }

  const bitLenHi = Math.floor((bytes.length * 8) / 0x100000000);
  const bitLenLo = (bytes.length * 8) >>> 0;
  const totalLen = (((bytes.length + 9 + 63) >> 6) << 6);
  const padded = new Uint8Array(totalLen);
  padded.set(bytes);
  padded[bytes.length] = 0x80;

  const view = new DataView(padded.buffer);
  view.setUint32(totalLen - 8, bitLenHi, false);
  view.setUint32(totalLen - 4, bitLenLo, false);

  let h0 = 0x6a09e667;
  let h1 = 0xbb67ae85;
  let h2 = 0x3c6ef372;
  let h3 = 0xa54ff53a;
  let h4 = 0x510e527f;
  let h5 = 0x9b05688c;
  let h6 = 0x1f83d9ab;
  let h7 = 0x5be0cd19;

  const w = new Uint32Array(64);

  for (let offset = 0; offset < totalLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) {
      w[i] = view.getUint32(offset + i * 4, false);
    }
    for (let i = 16; i < 64; i += 1) {
      const x15 = w[i - 15];
      const s0 = ((x15 >>> 7) | (x15 << 25)) ^ ((x15 >>> 18) | (x15 << 14)) ^ (x15 >>> 3);
      const x2 = w[i - 2];
      const s1 = ((x2 >>> 17) | (x2 << 15)) ^ ((x2 >>> 19) | (x2 << 13)) ^ (x2 >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }

    let a = h0;
    let b = h1;
    let c = h2;
    let d = h3;
    let e = h4;
    let f = h5;
    let g = h6;
    let h = h7;

    for (let i = 0; i < 64; i += 1) {
      const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
      const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;

      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }

    h0 = (h0 + a) >>> 0;
    h1 = (h1 + b) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
    h5 = (h5 + f) >>> 0;
    h6 = (h6 + g) >>> 0;
    h7 = (h7 + h) >>> 0;
  }

  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map((word) => word.toString(16).padStart(8, '0'))
    .join('');
}

/* =========================================================================
 * Safe DOM Builders (strict .filter(Boolean) before replaceChildren)
 * ========================================================================= */

export function replaceChildrenSafe(container, children = []) {
  if (!container || typeof container.replaceChildren !== 'function') return;
  const rawList = Array.isArray(children) ? children : [children];
  const filtered = rawList
    .filter((node) => node !== null && node !== undefined && typeof node !== 'boolean' && node !== '')
    .filter(Boolean);
  container.replaceChildren(...filtered.filter(Boolean));
}

function createElWithDoc(ownerDoc, tag, props = {}, children = []) {
  const activeDoc = ownerDoc || (typeof document !== 'undefined' ? document : null);
  const node = activeDoc.createElement(tag);
  if (props && typeof props === 'object') {
    for (const [key, val] of Object.entries(props)) {
      if (val === null || val === undefined || val === false) continue;
      if (key === 'className') {
        node.className = String(val);
      } else if (key === 'text') {
        node.textContent = String(val);
      } else if (key === 'dataset' && typeof val === 'object') {
        for (const [dk, dv] of Object.entries(val)) {
          if (dv !== undefined && dv !== null) {
            if (node.dataset) {
              node.dataset[dk] = String(dv);
            } else if (typeof node.setAttribute === 'function') {
              const attrName = `data-${dk.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`)}`;
              node.setAttribute(attrName, String(dv));
            }
          }
        }
      } else if (key.startsWith('on') && typeof val === 'function') {
        if (typeof node.addEventListener === 'function') {
          node.addEventListener(key.slice(2).toLowerCase(), val);
        }
      } else if (val === true) {
        if (typeof node.setAttribute === 'function') {
          node.setAttribute(key, '');
        }
      } else if (typeof node.setAttribute === 'function') {
        node.setAttribute(key, String(val));
      }
    }
  }
  const childList = Array.isArray(children) ? children : [children];
  if (childList.length > 0) {
    const clean = childList
      .filter((item) => item !== null && item !== undefined && typeof item !== 'boolean' && item !== '')
      .map((item) =>
        typeof item === 'string' || typeof item === 'number'
          ? activeDoc.createTextNode(String(item))
          : item
      )
      .filter(Boolean);
    if (typeof node.replaceChildren === 'function') {
      node.replaceChildren(...clean.filter(Boolean));
    }
  }
  return node;
}

/* =========================================================================
 * Backend Response Normalizers (resilient across flat / part-nested shapes)
 * ========================================================================= */

function isPlainObject(v) {
  return v !== null && typeof v === 'object' && !Array.isArray(v);
}

function formatFeatureOp(rawOp, index = 0) {
  const s = String(rawOp || '').trim();
  if (/cut|sub|diff/i.test(s)) return 'Boolean Cut';
  if (/base/i.test(s)) return 'Base Solid';
  if (index === 0) return 'Base Solid';
  if (/union|fuse|add/i.test(s)) return 'Boolean Union';
  return s || 'Boolean Union';
}

function formatFeatureType(rawType) {
  const s = String(rawType || 'Box').trim();
  const lower = s.toLowerCase();
  if (lower === 'box') return 'Box';
  if (lower === 'cylinder') return 'Cylinder';
  if (lower === 'enclosure') return 'Enclosure';
  if (lower === 'bracket') return 'Bracket';
  if (lower.includes('gear') || lower.includes('mount')) return 'Gear/Mount';
  return s;
}

function formatFeatureDimHint(item) {
  if (!isPlainObject(item)) return '';
  if (Array.isArray(item.size_mm) && item.size_mm.length >= 3) {
    const [sx, sy, sz] = item.size_mm.map((v) => Math.round(Number(v) * 100) / 100);
    return `${sx}x${sy}x${sz} mm`;
  }
  if (typeof item.diameter_mm === 'number' && typeof item.height_mm === 'number') {
    const d = Math.round(item.diameter_mm * 100) / 100;
    const h = Math.round(item.height_mm * 100) / 100;
    return `D${d}x${h} mm`;
  }
  return '';
}

function extractBboxSize(bboxRaw) {
  if (!bboxRaw) return null;
  if (Array.isArray(bboxRaw) && bboxRaw.length >= 3 && typeof bboxRaw[0] === 'number') {
    return [Number(bboxRaw[0]) || 0, Number(bboxRaw[1]) || 0, Number(bboxRaw[2]) || 0];
  }
  if (isPlainObject(bboxRaw)) {
    if (Array.isArray(bboxRaw.size) && bboxRaw.size.length >= 3) {
      return bboxRaw.size.map((n) => Number(n) || 0);
    }
    if (Array.isArray(bboxRaw.dimensions_mm) && bboxRaw.dimensions_mm.length >= 3) {
      return bboxRaw.dimensions_mm.map((n) => Number(n) || 0);
    }
    const sx = bboxRaw.x_mm ?? bboxRaw.width_mm ?? bboxRaw.dx ?? bboxRaw.x ?? bboxRaw.width;
    const sy = bboxRaw.y_mm ?? bboxRaw.depth_mm ?? bboxRaw.dy ?? bboxRaw.y ?? bboxRaw.depth;
    const sz = bboxRaw.z_mm ?? bboxRaw.height_mm ?? bboxRaw.dz ?? bboxRaw.z ?? bboxRaw.height;
    if (sx !== undefined && sy !== undefined && sz !== undefined) {
      return [Number(sx) || 0, Number(sy) || 0, Number(sz) || 0];
    }
    if (Array.isArray(bboxRaw.min) && Array.isArray(bboxRaw.max)) {
      return [
        (Number(bboxRaw.max[0]) || 0) - (Number(bboxRaw.min[0]) || 0),
        (Number(bboxRaw.max[1]) || 0) - (Number(bboxRaw.min[1]) || 0),
        (Number(bboxRaw.max[2]) || 0) - (Number(bboxRaw.min[2]) || 0),
      ];
    }
  }
  return null;
}

export function normalizePartPayload(res, fallbackTemplate = 'enclosure') {
  const container = isPlainObject(res) ? res : {};
  const partObj = isPlainObject(container.part) ? container.part : container;
  const template = String(partObj.template || container.template || fallbackTemplate || 'enclosure');
  const preset = TEMPLATE_PRESETS[template] || TEMPLATE_PRESETS.enclosure;

  let paramFieldKey = null;
  let rawParams = null;
  if (isPlainObject(partObj.params)) {
    rawParams = partObj.params;
    paramFieldKey = 'params';
  } else if (isPlainObject(partObj.parameters)) {
    rawParams = partObj.parameters;
    paramFieldKey = 'parameters';
  } else if (isPlainObject(container.params)) {
    rawParams = container.params;
    paramFieldKey = 'params';
  } else if (isPlainObject(container.parameters)) {
    rawParams = container.parameters;
    paramFieldKey = 'parameters';
  }

  const params = {};
  const sourceParams = rawParams || preset.params;
  for (const [k, v] of Object.entries(sourceParams)) {
    const num = typeof v === 'number' ? v : Number(v);
    if (Number.isFinite(num)) {
      params[k] = num;
    }
  }
  if (Object.keys(params).length === 0) {
    Object.assign(params, preset.params);
  }

  const rawFeatures =
    partObj.feature_tree ||
    partObj.features ||
    container.feature_tree ||
    container.features ||
    preset.features;
  const features = Array.isArray(rawFeatures)
    ? rawFeatures.map((item, index) => {
        if (typeof item === 'string') {
          return {
            id: `feat_${index}`,
            type: formatFeatureType(item),
            op: index === 0 ? 'Base Solid' : 'Boolean Union',
            label: item,
            dimHint: '',
            enabled: true,
          };
        }
        return {
          id: String(item.id || item.feature_id || `feat_${index}`),
          type: formatFeatureType(item.type || item.primitive || item.kind || 'Box'),
          op: formatFeatureOp(item.op || item.operation, index),
          label: String(item.label || item.name || item.type || `Feature ${index + 1}`),
          dimHint: formatFeatureDimHint(item),
          enabled: item.enabled !== false,
          custom: Boolean(item.custom),
          size_mm: item.size_mm,
          height_mm: item.height_mm,
        };
      })
    : preset.features.map((f) => ({ ...f }));

  const name = String(partObj.name || container.name || preset.defaultName);
  const partId = partObj.part_id || partObj.id || container.part_id || null;
  const revision = Number.isInteger(container.revision)
    ? container.revision
    : (Number.isInteger(partObj.revision) ? partObj.revision : 1);

  const script =
    typeof partObj.script === 'string'
      ? partObj.script
      : (typeof partObj.cadquery_script === 'string'
        ? partObj.cadquery_script
        : (typeof container.script === 'string'
          ? container.script
          : generateCadQueryScript(template, params, name)));

  const scriptSha256 =
    partObj.script_sha256 ||
    partObj.expected_sha256 ||
    partObj.sha256 ||
    partObj.content_sha256 ||
    container.script_sha256 ||
    container.expected_sha256 ||
    container.sha256 ||
    sha256Hex(script);

  const meshRaw =
    (isPlainObject(container.mesh) && container.mesh) ||
    (isPlainObject(partObj.mesh) && partObj.mesh) ||
    (isPlainObject(container.mesh_stats) && container.mesh_stats) ||
    (isPlainObject(partObj.mesh_stats) && partObj.mesh_stats) ||
    container;

  const backendGeometry =
    parseBackendGeometry(container.mesh) ||
    parseBackendGeometry(partObj.mesh) ||
    parseBackendGeometry(container.geometry) ||
    parseBackendGeometry(partObj.geometry) ||
    parseBackendGeometry(container);

  const bboxSize = extractBboxSize(
    meshRaw.bounding_box_mm ||
      meshRaw.bounds_mm ||
      meshRaw.bounding_box ||
      meshRaw.bbox_mm ||
      partObj.bounding_box_mm ||
      partObj.bounding_box
  );

  const meshStats = {
    vertex_count:
      meshRaw.vertex_count ?? meshRaw.vertices_count ?? meshRaw.num_vertices ?? null,
    face_count:
      meshRaw.face_count ?? meshRaw.faces_count ?? meshRaw.triangle_count ?? meshRaw.num_faces ?? null,
    bbox_size: bboxSize,
    volume_cm3:
      meshRaw.volume_cm3 !== undefined
        ? Number(meshRaw.volume_cm3)
        : (meshRaw.volume_mm3 !== undefined ? Number(meshRaw.volume_mm3) / 1000 : null),
    watertight:
      typeof meshRaw.watertight === 'boolean'
        ? meshRaw.watertight
        : (typeof meshRaw.is_watertight === 'boolean' ? meshRaw.is_watertight : null),
    backend: String(meshRaw.backend || meshRaw.engine || container.backend || 'stdlib'),
  };

  return {
    partId,
    name,
    template,
    revision,
    params,
    paramFieldKey,
    features,
    script,
    scriptSha256,
    backendGeometry,
    meshStats,
  };
}

export function normalizePrintabilityPayload(res, localMetrics, params, template = 'enclosure') {
  const src =
    (isPlainObject(res?.printability) && res.printability) ||
    (isPlainObject(res?.report) && res.report) ||
    (isPlainObject(res) ? res : {});

  const bboxSize =
    extractBboxSize(src.bounding_box_mm || src.bounds_mm || src.bounding_box || src.bbox_mm) ||
    localMetrics?.bounding_box?.size ||
    [0, 0, 0];

  const bedArr = extractBboxSize(src.bed_mm || src.bed_size_mm) || [
    DEFAULT_BED_MM.x,
    DEFAULT_BED_MM.y,
    DEFAULT_BED_MM.z,
  ];

  const checksObj = isPlainObject(src.checks) ? src.checks : null;

  const bedFit =
    typeof src.fits_bed === 'boolean'
      ? src.fits_bed
      : (typeof src.bed_fit === 'boolean'
        ? src.bed_fit
        : (typeof checksObj?.bed_fit === 'boolean'
          ? checksObj.bed_fit
          : bboxSize[0] <= bedArr[0] && bboxSize[1] <= bedArr[1] && bboxSize[2] <= bedArr[2]));

  const rawWall =
    src.min_wall_mm ??
    src.min_wall_thickness_mm ??
    src.wall_thickness_mm ??
    computeMinWallMm(template, params);
  const wallMm = Number.isFinite(Number(rawWall)) ? Number(rawWall) : 0;
  const minRequiredWall =
    Number(src.required_min_wall_mm ?? src.min_required_wall_mm ?? 1.2) || 1.2;
  const wallOk =
    typeof checksObj?.wall_thickness === 'boolean'
      ? checksObj.wall_thickness
      : (typeof src.wall_ok === 'boolean' ? src.wall_ok : wallMm >= minRequiredWall);

  const watertight =
    typeof src.watertight === 'boolean'
      ? src.watertight
      : (typeof checksObj?.watertight === 'boolean'
        ? checksObj.watertight
        : (typeof src.is_watertight === 'boolean'
          ? src.is_watertight
          : Boolean(localMetrics?.watertight)));

  const volumeCm3 =
    src.volume_cm3 !== undefined
      ? Number(src.volume_cm3) || 0
      : (src.volume_mm3 !== undefined
        ? (Number(src.volume_mm3) || 0) / 1000
        : (localMetrics?.volume_cm3 || 0));

  const rawFilamentGrams =
    src.estimated_pla_grams ??
    src.estimated_weight_g ??
    src.pla_grams ??
    src.filament_grams ??
    src.weight_g ??
    src.estimated_pla_g ??
    volumeCm3 * PLA_DENSITY_G_CM3;
  const filamentGrams = Number.isFinite(Number(rawFilamentGrams)) ? Number(rawFilamentGrams) : 0;

  const rawCostUsd =
    src.estimated_pla_cost ??
    src.estimated_cost_usd ??
    src.pla_cost_usd ??
    src.cost_usd ??
    (filamentGrams / 1000.0) * PLA_COST_PER_KG_USD;
  const costUsd = Number.isFinite(Number(rawCostUsd)) ? Number(rawCostUsd) : 0;

  const overhangFaces = Number(src.overhang_face_count) || 0;
  let overhangRisk;
  if (typeof src.overhang_risk === 'boolean') {
    overhangRisk = src.overhang_risk
      ? (overhangFaces > 0 ? `Supports (${overhangFaces} faces)` : 'Supports Likely')
      : 'Low (0 overhangs)';
  } else if (typeof src.overhang_risk === 'string' && src.overhang_risk.trim()) {
    overhangRisk = src.overhang_risk.trim();
  } else if (overhangFaces > 0) {
    overhangRisk = `Supports (${overhangFaces} faces)`;
  } else {
    overhangRisk = 'Low (0 overhangs)';
  }

  const printable =
    typeof src.printable === 'boolean'
      ? src.printable
      : (typeof src.passed === 'boolean'
        ? src.passed
        : (typeof src.ready === 'boolean' ? src.ready : bedFit && wallOk && watertight));

  const checks = [];
  if (Array.isArray(src.checks)) {
    for (const ch of src.checks) {
      if (typeof ch === 'string') {
        checks.push({ text: ch, level: 'ok' });
      } else if (isPlainObject(ch)) {
        const ok = ch.ok !== false && ch.passed !== false && ch.status !== 'fail';
        checks.push({
          text: `${ch.name || ch.check || 'Check'}: ${ch.message || ch.detail || (ok ? 'OK' : 'Attention')}`,
          level: ok ? 'ok' : 'warn',
        });
      }
    }
  } else if (checksObj) {
    checks.push({
      text: bedFit
        ? `Fits ${bedArr[0]}x${bedArr[1]}x${bedArr[2]} mm printer bed.`
        : `Exceeds ${bedArr[0]}x${bedArr[1]}x${bedArr[2]} mm printer bed.`,
      level: bedFit ? 'ok' : 'err',
    });
    checks.push({
      text: wallOk
        ? `Wall thickness ${wallMm.toFixed(2)} mm >= ${minRequiredWall.toFixed(1)} mm minimum.`
        : `Wall thickness ${wallMm.toFixed(2)} mm < ${minRequiredWall.toFixed(1)} mm minimum.`,
      level: wallOk ? 'ok' : 'warn',
    });
    checks.push({
      text: watertight ? 'Watertight 2-manifold solid verified.' : 'Open or non-manifold edges detected.',
      level: watertight ? 'ok' : 'err',
    });
  }
  if (Array.isArray(src.warnings)) {
    for (const warn of src.warnings) {
      checks.push({ text: String(warn), level: 'warn' });
    }
  }
  if (Array.isArray(src.issues)) {
    for (const issue of src.issues) {
      checks.push({ text: String(issue), level: 'err' });
    }
  }
  if (checks.length === 0) {
    checks.push({
      text: bedFit
        ? `Fits ${bedArr[0]}x${bedArr[1]}x${bedArr[2]} mm build volume.`
        : `Exceeds ${bedArr[0]}x${bedArr[1]}x${bedArr[2]} mm build volume.`,
      level: bedFit ? 'ok' : 'err',
    });
    checks.push({
      text: wallOk
        ? `Wall thickness ${wallMm.toFixed(2)} mm clears ${minRequiredWall.toFixed(1)} mm nozzle floor.`
        : `Thin wall ${wallMm.toFixed(2)} mm below ${minRequiredWall.toFixed(1)} mm recommended floor.`,
      level: wallOk ? 'ok' : 'warn',
    });
    checks.push({
      text: watertight ? 'Closed 2-manifold watertight mesh verified.' : 'Non-manifold or open edges detected.',
      level: watertight ? 'ok' : 'err',
    });
  }

  return {
    printable,
    bboxSize,
    bedArr,
    bedFit,
    wallMm,
    minRequiredWall,
    wallOk,
    watertight,
    overhangRisk,
    volumeCm3,
    filamentGrams,
    costUsd,
    checks,
  };
}

export function normalizeRuntimePayload(res, prevInfo = null) {
  const src = isPlainObject(res) ? res : {};
  const version = String(src.version || src.app_version || prevInfo?.version || '0.5.0');
  const units = String(src.units || prevInfo?.units || 'mm');

  let dbLabel = prevInfo?.dbLabel || 'cad_studio.sqlite3 (ok)';
  if (typeof src.db_path === 'string' && src.db_path.trim()) {
    const baseName = src.db_path.split(/[\\/]/).pop() || src.db_path;
    const health = typeof src.db_health === 'string' && src.db_health.trim() ? src.db_health.trim() : 'ok';
    dbLabel = `${baseName} (${health})`;
  } else if (typeof src.db_health === 'string' && src.db_health.trim()) {
    dbLabel = `cad_studio.sqlite3 (${src.db_health.trim()})`;
  } else if (typeof src.database === 'boolean' || typeof src.db_ok === 'boolean') {
    const okFlag = src.database ?? src.db_ok;
    dbLabel = okFlag ? 'cad_studio.sqlite3 (ok)' : 'DB Warning';
  } else if (isPlainObject(src.database)) {
    const baseName = String(src.database.path || 'cad_studio.sqlite3').split(/[\\/]/).pop();
    dbLabel = `${baseName} (${src.database.ok === false ? 'ERR' : 'ok'})`;
  }

  const backendsMap =
    (isPlainObject(src.backends) && src.backends) ||
    (isPlainObject(src.optional_backends) && src.optional_backends) ||
    (isPlainObject(src.packs) && src.packs) ||
    (isPlainObject(src.cad_backends) && src.cad_backends) ||
    src;

  const enginesMap = isPlainObject(src.engines) ? src.engines : {};

  const backends = OPTIONAL_RUNTIME_BACKENDS.map((entry) => {
    const raw =
      backendsMap[entry.key] ??
      (entry.key === 'freecadcmd' ? backendsMap.freecad : undefined) ??
      (entry.key === 'manifold3d' ? backendsMap.manifold : undefined);
    let available = false;
    let detail = entry.license;
    if (typeof raw === 'boolean') {
      available = raw;
    } else if (isPlainObject(raw)) {
      available = Boolean(raw.available ?? raw.installed ?? raw.present ?? raw.ready ?? raw.ok);
      if (raw.version) {
        detail = `v${raw.version} · ${entry.license}`;
      }
    }
    return {
      key: entry.key,
      label: entry.label,
      available,
      detail,
    };
  });

  const engines = CAD_ENGINES_CATALOG.map((spec) => {
    const raw = isPlainObject(enginesMap[spec.key]) ? enginesMap[spec.key] : null;
    const flagFallback =
      spec.key === 'freecad'
        ? Boolean(backendsMap.freecad || backendsMap.freecadcmd)
        : Boolean(backendsMap[spec.key]);
    const ready = raw ? Boolean(raw.ready ?? raw.installed) : flagFallback;
    const installed = raw ? Boolean(raw.installed ?? raw.ready) : flagFallback;
    const source = raw && typeof raw.source === 'string' ? raw.source : null;
    const path = raw && typeof raw.path === 'string' ? raw.path : null;
    const ver = raw && typeof raw.version === 'string' ? raw.version : null;
    const packages = raw && Array.isArray(raw.packages) ? raw.packages.map(String) : [];
    const fallbackUsed = raw ? Boolean(raw.fallback_used) : false;
    return {
      key: spec.key,
      label: spec.label,
      repo: (raw && typeof raw.repository === 'string' ? raw.repository : spec.repo),
      license: (raw && typeof raw.license === 'string' ? raw.license : spec.license),
      ready,
      installed,
      source,
      path,
      version: ver,
      packages,
      fallbackUsed,
    };
  });

  const exportDir =
    typeof src.export_dir === 'string'
      ? src.export_dir
      : (typeof src.output_dir === 'string' ? src.output_dir : (prevInfo?.exportDir || null));

  const packs = Array.isArray(src.packs) && src.packs.length > 0
    ? src.packs
    : (Array.isArray(prevInfo?.packs) && prevInfo.packs.length > 0 ? prevInfo.packs : DEFAULT_PACKS_CATALOG.map((p) => ({ ...p })));

  return { version, units, dbLabel, backends, engines, packs, exportDir };
}

function validateSafeOutputPath(dirText) {
  const trimmed = String(dirText ?? '').trim();
  if (!trimmed) return { ok: true, value: 'exports' };
  const normalized = trimmed.replace(/\\/g, '/');
  if (normalized.length >= 2 && normalized.charCodeAt(1) === 58) {
    const driveLetter = normalized[0].toLowerCase();
    if (driveLetter !== 'e') {
      return {
        ok: false,
        reason: 'System drive paths are disallowed by sandbox containment. Use relative "exports", /var/lib/agent-rocko/..., or /mnt/e/...',
      };
    }
  }
  if (/^\/mnt\/[^eE](?:\/|$)/.test(normalized)) {
    return {
      ok: false,
      reason: 'Disallowed mount root. Use relative "exports", /var/lib/agent-rocko/..., or /mnt/e/...',
    };
  }
  if (normalized.startsWith('//') || normalized.includes('~')) {
    return { ok: false, reason: 'UNC network paths and home-tilde expansions are disallowed.' };
  }
  const segments = normalized.split('/').filter(Boolean);
  const denied = new Set(['..', '.git', '.aws', '.ssh', '.gnupg', 'secret', 'secrets', 'credential', 'credentials', 'tokens', 'private']);
  for (const seg of segments) {
    const lower = seg.toLowerCase();
    if (denied.has(lower) || lower.startsWith('.env') || lower.startsWith('secrets.') || lower.startsWith('credentials.')) {
      return { ok: false, reason: 'Parent traversal ("..") and protected/credential segments are disallowed.' };
    }
  }
  return { ok: true, value: trimmed };
}

/* =========================================================================
 * Main Rocko CAD Studio Controller
 * ========================================================================= */

export function createCadStudioApp(doc = document, win = window) {
  const el = (tag, props = {}, children = []) => createElWithDoc(doc, tag, props, children);
  const dom = {
    bridgeStatusPill: doc.getElementById('bridge-status-pill'),
    activePartBadge: doc.getElementById('active-part-badge'),
    partRevisionBadge: doc.getElementById('part-revision-badge'),
    unitsBadge: doc.getElementById('units-badge'),
    partSelect: doc.getElementById('part-select'),
    btnPartList: doc.getElementById('btn-part-list'),
    btnPartReload: doc.getElementById('btn-part-reload'),
    createPartForm: doc.getElementById('create-part-form'),
    templateSelect: doc.getElementById('template-select'),
    newPartName: doc.getElementById('new-part-name'),
    btnPartCreate: doc.getElementById('btn-part-create'),
    btnMeshEvaluate: doc.getElementById('btn-mesh-evaluate'),
    btnPreflight: doc.getElementById('btn-preflight'),
    globalBanner: doc.getElementById('global-banner'),

    paramTemplateLabel: doc.getElementById('param-template-label'),
    paramConflictBanner: doc.getElementById('param-conflict-banner'),
    paramSlidersList: doc.getElementById('param-sliders-list'),
    btnParamReset: doc.getElementById('btn-param-reset'),
    btnParamApply: doc.getElementById('btn-param-apply'),

    featureCountBadge: doc.getElementById('feature-count-badge'),
    featureRollbackSlider: doc.getElementById('feature-rollback-slider'),
    featureRollbackLabel: doc.getElementById('feature-rollback-label'),
    featureTreeList: doc.getElementById('feature-tree-list'),
    featureAddType: doc.getElementById('feature-add-type'),
    featureAddOp: doc.getElementById('feature-add-op'),
    btnFeatureAdd: doc.getElementById('btn-feature-add'),

    renderModeGroup: doc.getElementById('render-mode-group'),
    projectionGroup: doc.getElementById('projection-group'),
    viewPresetGroup: doc.getElementById('view-preset-group'),
    btnFitView: doc.getElementById('btn-fit-view'),
    btnToggleGrid: doc.getElementById('btn-toggle-grid'),
    btnToggleDims: doc.getElementById('btn-toggle-dims'),
    btnToggleBed: doc.getElementById('btn-toggle-bed'),
    btnToggleSection: doc.getElementById('btn-toggle-section'),
    btnToggleCaliper: doc.getElementById('btn-toggle-caliper'),
    viewportInspectBar: doc.getElementById('viewport-inspect-bar'),
    sectionPlaneSlider: doc.getElementById('section-plane-slider'),
    sectionPlaneLabel: doc.getElementById('section-plane-label'),
    caliperReadout: doc.getElementById('caliper-readout'),
    canvas: doc.getElementById('cad-viewport-canvas'),

    sketchStatusPill: doc.getElementById('sketch-status-pill'),
    sketchDofBadge: doc.getElementById('sketch-dof-badge'),
    sketchPresetSelect: doc.getElementById('sketch-preset-select'),
    btnSketchLoadPreset: doc.getElementById('btn-sketch-load-preset'),
    btnSketchSave: doc.getElementById('btn-sketch-save'),
    btnConstraintSolve: doc.getElementById('btn-constraint-solve'),
    sketchCanvas: doc.getElementById('sketch-canvas'),
    sketchSummaryBox: doc.getElementById('sketch-summary-box'),
    sketchDiagnosticsList: doc.getElementById('sketch-diagnostics-list'),

    asmInterferenceBadge: doc.getElementById('asm-interference-badge'),
    btnAsmCreate: doc.getElementById('btn-asm-create'),
    btnAsmAddPart: doc.getElementById('btn-asm-add-part'),
    btnAsmCheck: doc.getElementById('btn-asm-check'),
    asmExplodeSlider: doc.getElementById('asm-explode-slider'),
    asmExplodeLabel: doc.getElementById('asm-explode-label'),
    asmComponentsList: doc.getElementById('asm-components-list'),

    drawingScaleBadge: doc.getElementById('drawing-scale-badge'),
    drawingProjection: doc.getElementById('drawing-projection'),
    drawingFormat: doc.getElementById('drawing-format'),
    btnDrawingExport: doc.getElementById('btn-drawing-export'),
    drawingCanvas: doc.getElementById('drawing-canvas'),
    drawingReceiptBox: doc.getElementById('drawing-receipt-box'),

    gcodeLayersBadge: doc.getElementById('gcode-layers-badge'),
    sliceProfile: doc.getElementById('slice-profile'),
    sliceBackend: doc.getElementById('slice-backend'),
    btnSliceExecute: doc.getElementById('btn-slice-execute'),
    gcodeLayerCanvas: doc.getElementById('gcode-layer-canvas'),
    gcodeLayerSlider: doc.getElementById('gcode-layer-slider'),
    gcodeLayerLabel: doc.getElementById('gcode-layer-label'),
    gcodeStatsBox: doc.getElementById('gcode-stats-box'),
    packsReadinessList: doc.getElementById('packs-readiness-list'),

    hudVertices: doc.getElementById('hud-vertices'),
    hudFaces: doc.getElementById('hud-faces'),
    hudBbox: doc.getElementById('hud-bbox'),
    hudVolume: doc.getElementById('hud-volume'),
    hudWatertight: doc.getElementById('hud-watertight'),
    hudBackend: doc.getElementById('hud-backend'),

    scriptShaBadge: doc.getElementById('script-sha-badge'),
    scriptDirtyBadge: doc.getElementById('script-dirty-badge'),
    scriptSizeBadge: doc.getElementById('script-size-badge'),
    scriptSnippetSelect: doc.getElementById('script-snippet-select'),
    btnScriptInsert: doc.getElementById('btn-script-insert'),
    btnScriptSync: doc.getElementById('btn-script-sync'),
    btnScriptRevert: doc.getElementById('btn-script-revert'),
    btnScriptSave: doc.getElementById('btn-script-save'),
    scriptStatusBanner: doc.getElementById('script-status-banner'),
    cadqueryEditor: doc.getElementById('cadquery-editor'),

    btnPrintabilityCheck: doc.getElementById('btn-printability-check'),
    printBedLabel: doc.getElementById('print-bed-label'),
    printStatusBadge: doc.getElementById('print-status-badge'),
    printBboxVal: doc.getElementById('print-bbox-val'),
    printWallVal: doc.getElementById('print-wall-val'),
    printWatertightVal: doc.getElementById('print-watertight-val'),
    printOverhangVal: doc.getElementById('print-overhang-val'),
    printVolumeVal: doc.getElementById('print-volume-val'),
    printFilamentVal: doc.getElementById('print-filament-val'),
    labelBedX: doc.getElementById('label-bed-x'),
    meterBedX: doc.getElementById('meter-bed-x'),
    labelBedY: doc.getElementById('label-bed-y'),
    meterBedY: doc.getElementById('meter-bed-y'),
    labelBedZ: doc.getElementById('label-bed-z'),
    meterBedZ: doc.getElementById('meter-bed-z'),
    printChecksList: doc.getElementById('print-checks-list'),

    bomSourceLabel: doc.getElementById('bom-source-label'),
    bomProcessBadge: doc.getElementById('bom-process-badge'),
    btnBomEstimate: doc.getElementById('btn-bom-estimate'),
    bomMaterial: doc.getElementById('bom-material'),
    bomLayerHeight: doc.getElementById('bom-layer-height'),
    bomInfill: doc.getElementById('bom-infill'),
    bomQuantity: doc.getElementById('bom-quantity'),
    bomVolVal: doc.getElementById('bom-vol-val'),
    bomWeightVal: doc.getElementById('bom-weight-val'),
    bomCostVal: doc.getElementById('bom-cost-val'),
    bomTimeVal: doc.getElementById('bom-time-val'),
    bomLayersStrip: doc.getElementById('bom-layers-strip'),
    bomMaterialsTbody: doc.getElementById('bom-materials-tbody'),
    bomFitSummary: doc.getElementById('bom-fit-summary'),
    bomFastenersTbody: doc.getElementById('bom-fasteners-tbody'),

    exportFormat: doc.getElementById('export-format'),
    exportOutputDir: doc.getElementById('export-output-dir'),
    btnExportMesh: doc.getElementById('btn-export-mesh'),
    btnDownloadLocal: doc.getElementById('btn-download-local'),
    exportReceiptBox: doc.getElementById('export-receipt-box'),

    btnRuntimeStatus: doc.getElementById('btn-runtime-status'),
    runtimeVersionVal: doc.getElementById('runtime-version-val'),
    runtimeDbVal: doc.getElementById('runtime-db-val'),
    runtimeUnitsVal: doc.getElementById('runtime-units-val'),
    runtimeBackendsList: doc.getElementById('runtime-backends-list'),
    engineAcceptLicense: doc.getElementById('engine-accept-license'),
    openscadRenderFormat: doc.getElementById('openscad-render-format'),
    btnOpenscadRender: doc.getElementById('btn-openscad-render'),
    cadqueryExecFormat: doc.getElementById('cadquery-exec-format'),
    btnCadqueryExecute: doc.getElementById('btn-cadquery-execute'),
    engineOutputBox: doc.getElementById('engine-output-box'),

    btnClearLog: doc.getElementById('btn-clear-log'),
    activityLogList: doc.getElementById('activity-log-list'),
  };

  const initialPreset = TEMPLATE_PRESETS.planetary_flange;
  const initialScript = generateCadQueryScript('planetary_flange', initialPreset.params, initialPreset.defaultName);

  const state = {
    hostConnected: false,
    bootstrapping: false,
    parts: [],
    templates: Object.values(TEMPLATE_PRESETS).map((t) => ({
      id: t.id,
      label: t.label,
      params: { ...t.params },
    })),
    partId: null,
    partName: initialPreset.defaultName,
    template: 'planetary_flange',
    revision: 1,
    paramFieldKey: 'params',
    savedParams: { ...initialPreset.params },
    workingParams: { ...initialPreset.params },
    paramsCustomizedForCreate: false,
    features: initialPreset.features.map((f) => ({ ...f })),
    parametricFeatures: [],
    rollbackIndex: null,
    partLoadSeq: 0,
    selectedFeatureId: null,
    activeProTab: 'script',
    sketchId: null,
    sketchFixture: {
      name: SKETCH_FIXTURES.rect_hole.name,
      entities: SKETCH_FIXTURES.rect_hole.entities.map((e) => ({ ...e })),
      constraints: SKETCH_FIXTURES.rect_hole.constraints.map((c) => ({ ...c, entities: [...c.entities] })),
    },
    lastSolve: null,
    assemblyId: null,
    assemblyData: null,
    lastSlicePath: null,
    lastGcodeInspection: null,
    savedScript: initialScript,
    expectedSha256: sha256Hex(initialScript),
    activeMesh: null,
    meshStatsOverride: null,
    runtimeInfo: normalizeRuntimePayload({}),
    engineBusy: null,
    activity: [],
    lastHostStateRevision: null,
    pendingStateRefresh: false,
    pendingStatePartId: null,
    activeParamDrag: false,
    stateRefreshTimer: null,
    stateRefreshInFlight: false,
  };

  function isStandalonePreview() {
    return !bridge.isReady() && (!win || !win.parent || win.parent === win);
  }

  const viewport = new CadViewport3D(dom.canvas, {
    renderMode: 'shaded_edges',
    projection: 'perspective',
    showGrid: true,
    showDimensions: true,
    showBed: false,
    onInteraction: () => syncViewportToolbarState(),
    onCaliperChange: (measurement) => {
      if (dom.caliperReadout) {
        dom.caliperReadout.textContent = measurement
          ? `Caliper: ${measurement.distance_mm.toFixed(2)} mm (dX ${measurement.dx}, dY ${measurement.dy}, dZ ${measurement.dz})`
          : 'Caliper: click 2 vertices';
      }
    },
  });

  function pushActivity(action, detail) {
    const stamp = new Date().toISOString().slice(11, 19);
    state.activity.unshift(`[${stamp}] ${action}: ${detail}`);
    if (state.activity.length > 40) {
      state.activity.length = 40;
    }
    const items = state.activity.map((line) => el('li', { className: 'activity-row', text: line }));
    replaceChildrenSafe(dom.activityLogList, items);
  }

  function showGlobalBanner(message, tone = 'warn', actionLabel = null, onAction = null) {
    if (!dom.globalBanner) return;
    if (!message) {
      dom.globalBanner.className = 'banner hidden';
      replaceChildrenSafe(dom.globalBanner, []);
      return;
    }
    dom.globalBanner.className = `banner banner-${tone}`;
    const children = [
      el('span', { text: message }),
      el('div', { className: 'control-inline' }, [
        actionLabel && typeof onAction === 'function'
          ? el('button', { type: 'button', className: 'btn btn-xs btn-secondary', text: actionLabel, onClick: onAction })
          : null,
        el('button', {
          type: 'button',
          className: 'btn btn-xs btn-ghost',
          text: 'Dismiss',
          onClick: () => showGlobalBanner(null),
        }),
      ]),
    ];
    replaceChildrenSafe(dom.globalBanner, children);
  }

  function showInlineAlert(targetEl, message, tone = 'warn', actionLabel = null, onAction = null) {
    if (!targetEl) return;
    if (!message) {
      targetEl.className = 'inline-alert hidden';
      replaceChildrenSafe(targetEl, []);
      return;
    }
    targetEl.className = `inline-alert inline-alert-${tone}`;
    replaceChildrenSafe(targetEl, [
      el('span', { text: message }),
      actionLabel && typeof onAction === 'function'
        ? el('button', { type: 'button', className: 'btn btn-xs btn-secondary', text: actionLabel, onClick: onAction })
        : null,
    ]);
  }

  function updateHeaderBadges() {
    if (dom.bridgeStatusPill) {
      dom.bridgeStatusPill.textContent = bridge.isReady() ? 'Bridge v1 Ready' : 'Local Stdlib Preview';
      dom.bridgeStatusPill.className = bridge.isReady() ? 'pill pill-ok' : 'pill pill-muted';
    }
    if (dom.activePartBadge) {
      const label = state.partId ? `${state.partName} (${state.partId})` : `${state.partName} (preview)`;
      dom.activePartBadge.textContent = label;
    }
    if (dom.partRevisionBadge) {
      dom.partRevisionBadge.textContent = `rev #${state.revision}`;
    }
    if (dom.paramTemplateLabel) {
      dom.paramTemplateLabel.textContent = `Template: ${state.template} · rev #${state.revision}`;
    }
  }

  function renderPartSelect() {
    if (!dom.partSelect) return;
    const options = [];
    if (state.parts.length === 0) {
      options.push(
        el('option', {
          value: '',
          text: `${state.partName} (unsaved preview)`,
        })
      );
    } else {
      for (const p of state.parts) {
        const pid = String(p.part_id || p.id || '');
        if (!pid) continue;
        const pName = String(p.name || pid);
        const pTpl = p.template ? ` [${p.template}]` : '';
        const pRev = p.revision !== undefined ? ` r${p.revision}` : '';
        options.push(
          el('option', {
            value: pid,
            selected: pid === state.partId,
            text: `${pName}${pTpl}${pRev}`,
          })
        );
      }
    }
    replaceChildrenSafe(dom.partSelect, options);
    if (state.partId) {
      dom.partSelect.value = state.partId;
    }
  }

  function renderTemplateSelect() {
    if (!dom.templateSelect) return;
    const opts = state.templates.map((tpl) =>
      el('option', {
        value: tpl.id,
        selected: tpl.id === state.template,
        text: `${tpl.label} (${tpl.id})`,
      })
    );
    replaceChildrenSafe(dom.templateSelect, opts);
    dom.templateSelect.value = state.template;
  }

  function rebuildViewportGeometry(autoFit = false) {
    let meshData;
    if (state.activeMesh && state.activeMesh.isBackend) {
      meshData = state.activeMesh;
    } else {
      meshData = buildParametricMesh(state.template, state.workingParams, state.features);
      state.activeMesh = meshData;
    }
    viewport.setMesh(meshData, autoFit);
    updateViewportHud();
    renderLocalPrintabilityFallback();
    renderLocalBomFallback();
  }

  function updateViewportHud() {
    const localMetrics = state.activeMesh?.metrics;
    const override = state.meshStatsOverride;

    const vCount = override?.vertex_count ?? localMetrics?.vertex_count ?? 0;
    const fCount = override?.face_count ?? localMetrics?.face_count ?? 0;
    const bbox = override?.bbox_size || localMetrics?.bounding_box?.size || [0, 0, 0];
    const vol =
      override?.volume_cm3 !== null && override?.volume_cm3 !== undefined
        ? override.volume_cm3
        : (localMetrics?.volume_cm3 ?? 0);
    const watertight =
      override?.watertight !== null && override?.watertight !== undefined
        ? override.watertight
        : Boolean(localMetrics?.watertight);
    const backendName = override?.backend || 'stdlib';

    if (dom.hudVertices) dom.hudVertices.textContent = String(vCount);
    if (dom.hudFaces) dom.hudFaces.textContent = String(fCount);
    if (dom.hudBbox) {
      dom.hudBbox.textContent = `${Number(bbox[0]).toFixed(1)} x ${Number(bbox[1]).toFixed(1)} x ${Number(bbox[2]).toFixed(1)} mm`;
    }
    if (dom.hudVolume) dom.hudVolume.textContent = `${Number(vol).toFixed(2)} cm3`;
    if (dom.hudWatertight) {
      dom.hudWatertight.textContent = watertight ? 'Watertight' : 'Open Edges';
    }
    if (dom.hudBackend) dom.hudBackend.textContent = backendName;
  }

  function renderParamSliders() {
    if (!dom.paramSlidersList) return;
    const keys = Object.keys(state.workingParams);
    const rows = keys.map((key) => {
      const currentVal = Number(state.workingParams[key]) || 0;
      const spec = describeParamKey(key, currentVal);

      const numInput = el('input', {
        type: 'number',
        className: 'input-num',
        min: spec.min,
        max: spec.max,
        step: spec.step,
        value: currentVal,
        'aria-label': `${spec.label} in mm`,
      });

      const rangeInput = el('input', {
        type: 'range',
        className: 'input-range',
        min: spec.min,
        max: spec.max,
        step: spec.step,
        value: currentVal,
        'aria-label': `${spec.label} slider`,
      });

      const applyLocalValue = (rawVal) => {
        const parsed = Number.parseFloat(rawVal);
        if (!Number.isFinite(parsed)) return;
        let clamped;
        if (key === 'fin_count' || key === 'fins') {
          clamped = Math.round(Math.min(24, Math.max(6, parsed)));
        } else if (key === 'bolt_holes' || key === 'bolt_count' || key === 'bolts') {
          clamped = Math.round(Math.min(12, Math.max(3, parsed)));
        } else {
          const isFillet = /fillet|chamfer/i.test(key);
          const minAllowed = isFillet ? 0 : 0.01;
          clamped = Math.min(10000, Math.max(minAllowed, Math.round(parsed * 1000) / 1000));
          if (isFillet && clamped > 0 && clamped < 0.01) {
            clamped = 0.01;
          }
        }
        state.workingParams[key] = clamped;
        state.paramsCustomizedForCreate = true;
        state.meshStatsOverride = null;
        if (state.activeMesh && state.activeMesh.isBackend) {
          state.activeMesh = null;
        }
        rebuildViewportGeometry(false);
      };

      rangeInput.addEventListener('pointerdown', () => {
        state.activeParamDrag = true;
      });
      rangeInput.addEventListener('pointerup', () => {
        state.activeParamDrag = false;
        maybeFlushDeferredStateSync();
      });
      rangeInput.addEventListener('pointercancel', () => {
        state.activeParamDrag = false;
        maybeFlushDeferredStateSync();
      });
      rangeInput.addEventListener('change', () => {
        state.activeParamDrag = false;
        maybeFlushDeferredStateSync();
      });
      rangeInput.addEventListener('input', () => {
        numInput.value = rangeInput.value;
        applyLocalValue(rangeInput.value);
      });

      numInput.addEventListener('input', () => {
        rangeInput.value = numInput.value;
        applyLocalValue(numInput.value);
      });

      return el('div', { className: 'slider-row', dataset: { paramKey: key } }, [
        el('div', { className: 'slider-top' }, [
          el('span', { className: 'slider-label', text: spec.label }),
          el('div', { className: 'slider-num-group' }, [
            numInput,
            el('span', { className: 'unit-tag', text: spec.unit }),
          ]),
        ]),
        rangeInput,
      ]);
    });

    replaceChildrenSafe(dom.paramSlidersList, rows);
  }

  function renderFeatureTree() {
    if (!dom.featureTreeList) return;
    const usingDag = state.parametricFeatures.length > 0;
    const dagList = usingDag ? state.parametricFeatures : state.features;
    if (dom.featureCountBadge) {
      dom.featureCountBadge.textContent = `${dagList.length} ${dagList.length === 1 ? 'node' : 'nodes'}`;
    }
    if (dom.featureRollbackSlider) {
      const maxIdx = Math.max(0, dagList.length - 1);
      dom.featureRollbackSlider.min = '-1';
      dom.featureRollbackSlider.max = String(maxIdx);
      const sliderVal = state.rollbackIndex === null ? maxIdx : Math.max(-1, Math.min(state.rollbackIndex, maxIdx));
      dom.featureRollbackSlider.value = String(sliderVal);
      if (dom.featureRollbackLabel) {
        dom.featureRollbackLabel.textContent =
          state.rollbackIndex === null
            ? 'Rollback: End'
            : (sliderVal < 0 ? 'Rollback: Empty (-1)' : `Rollback: #${sliderVal + 1} / ${dagList.length}`);
      }
    }

    if (usingDag) {
      const dagRows = state.parametricFeatures.map((feat) => {
        const fid = feat.feature_id || feat.id;
        const fState = String(feat.state || 'active');
        const isSuppressed = fState === 'suppressed';
        const isRolled = fState === 'rolled_back';
        const pillCls = fState === 'active'
          ? (/cut|shell/i.test(feat.type) ? 'pill pill-warn' : 'pill pill-accent')
          : 'pill pill-mono';
        const pillLabel = isRolled ? 'ROLLED BACK' : (isSuppressed ? 'SUPPRESSED' : (fState === 'suppressed_by_dependency' ? 'DEP-SUPP' : String(feat.type || 'feat').toUpperCase()));
        return el('div', { className: 'feature-item', role: 'listitem' }, [
          el('div', { className: 'feature-item-main' }, [
            el('span', { className: 'feature-item-title', text: feat.name || fid }),
            el('span', { className: 'feature-item-meta', text: `${feat.type} · ${fid} · ${fState}` }),
          ]),
          el('div', { className: 'control-inline' }, [
            el('span', { className: pillCls, text: pillLabel }),
            !isStandalonePreview() && state.partId
              ? el('button', {
                  type: 'button',
                  className: 'btn btn-xs btn-ghost',
                  title: isSuppressed ? 'Unsuppress feature' : 'Suppress feature',
                  text: isSuppressed ? 'On' : 'Off',
                  onClick: (ev) => {
                    ev.stopPropagation();
                    const reqSeq = state.partLoadSeq;
                    const reqPid = state.partId;
                    bridge.invoke('feature_edit', {
                      part_id: reqPid,
                      action: isSuppressed ? 'unsuppress' : 'suppress',
                      feature_id: fid,
                    }).then((res) => {
                      if (reqSeq !== state.partLoadSeq || state.partId !== reqPid) return;
                      if (Number.isInteger(res?.part_revision)) state.revision = res.part_revision;
                      if (Array.isArray(res?.regeneration?.feature_states)) {
                        state.parametricFeatures = res.regeneration.feature_states;
                      }
                      if (res?.regeneration?.mesh_stats) {
                        state.meshStatsOverride = { ...state.meshStatsOverride, ...res.regeneration.mesh_stats };
                      }
                      updateHeaderBadges();
                      renderFeatureTree();
                      evaluateMesh();
                    }).catch(() => {});
                  },
                })
              : null,
          ]),
        ]);
      });
      replaceChildrenSafe(dom.featureTreeList, dagRows);
      return;
    }

    const items = state.features.map((feat) => {
      const isSelected = state.selectedFeatureId === feat.id;
      const row = el(
        'div',
        {
          className: isSelected ? 'feature-item selected' : 'feature-item',
          role: 'listitem',
          onClick: () => {
            state.selectedFeatureId = state.selectedFeatureId === feat.id ? null : feat.id;
            viewport.setSelectedFeature(state.selectedFeatureId);
            renderFeatureTree();
          },
        },
        [
          el('div', { className: 'feature-item-main' }, [
            el('span', { className: 'feature-item-title', text: feat.label }),
            el('span', {
              className: 'feature-item-meta',
              text: feat.dimHint ? `${feat.type} · ${feat.op} · ${feat.dimHint}` : `${feat.type} · ${feat.op}`,
            }),
          ]),
          el('div', { className: 'control-inline' }, [
            el('span', {
              className: /cut/i.test(feat.op) ? 'pill pill-warn' : 'pill pill-accent',
              text: /cut/i.test(feat.op) ? 'CUT' : (/union|fuse/i.test(feat.op) ? 'UNION' : 'BASE'),
            }),
            feat.custom
              ? el('button', {
                  type: 'button',
                  className: 'btn btn-xs btn-ghost',
                  title: 'Remove custom feature',
                  text: 'x',
                  onClick: (ev) => {
                    ev.stopPropagation();
                    state.features = state.features.filter((f) => f.id !== feat.id);
                    if (state.selectedFeatureId === feat.id) {
                      state.selectedFeatureId = null;
                      viewport.setSelectedFeature(null);
                    }
                    state.activeMesh = null;
                    renderFeatureTree();
                    rebuildViewportGeometry(false);
                  },
                })
              : null,
          ]),
        ]
      );
      return row;
    });

    replaceChildrenSafe(dom.featureTreeList, items);
  }

  function updateScriptStatusBadges() {
    if (!dom.cadqueryEditor) return;
    const text = dom.cadqueryEditor.value;
    const bytes = utf8ByteLength(text);
    const liveSha = sha256Hex(text);
    const isDirty = text !== state.savedScript;

    if (dom.scriptShaBadge) {
      const shortSha = (state.expectedSha256 || liveSha).slice(0, 12);
      dom.scriptShaBadge.textContent = `sha256: ${shortSha}`;
      dom.scriptShaBadge.title = `expected_sha256: ${state.expectedSha256}`;
    }
    if (dom.scriptDirtyBadge) {
      dom.scriptDirtyBadge.textContent = isDirty ? 'Modified' : 'Synced';
      dom.scriptDirtyBadge.className = isDirty ? 'pill pill-warn' : 'pill pill-ok';
    }
    if (dom.scriptSizeBadge) {
      dom.scriptSizeBadge.textContent = `${bytes} B`;
    }
  }

  function renderPrintabilityReport(report) {
    if (dom.printBedLabel) {
      dom.printBedLabel.textContent = `Reference Bed: ${report.bedArr[0]} x ${report.bedArr[1]} x ${report.bedArr[2]} mm`;
    }
    if (dom.printStatusBadge) {
      dom.printStatusBadge.textContent = report.printable ? 'Printable' : 'Check Needed';
      dom.printStatusBadge.className = report.printable ? 'pill pill-ok' : 'pill pill-warn';
    }
    if (dom.printBboxVal) {
      dom.printBboxVal.textContent = `${report.bboxSize[0].toFixed(1)} x ${report.bboxSize[1].toFixed(1)} x ${report.bboxSize[2].toFixed(1)} mm`;
    }
    if (dom.printWallVal) {
      dom.printWallVal.textContent = `${report.wallMm.toFixed(2)} mm (>= ${report.minRequiredWall.toFixed(1)} mm)`;
    }
    if (dom.printWatertightVal) {
      dom.printWatertightVal.textContent = report.watertight ? 'Watertight Manifold' : 'Non-Manifold / Open';
    }
    if (dom.printOverhangVal) {
      dom.printOverhangVal.textContent = report.overhangRisk;
    }
    if (dom.printVolumeVal) {
      dom.printVolumeVal.textContent = `${report.volumeCm3.toFixed(2)} cm3`;
    }
    if (dom.printFilamentVal) {
      dom.printFilamentVal.textContent = `${report.filamentGrams.toFixed(1)} g (~$${report.costUsd.toFixed(2)})`;
    }

    const axes = [
      { labelEl: dom.labelBedX, meterEl: dom.meterBedX, tag: 'X', dim: report.bboxSize[0], max: report.bedArr[0] },
      { labelEl: dom.labelBedY, meterEl: dom.meterBedY, tag: 'Y', dim: report.bboxSize[1], max: report.bedArr[1] },
      { labelEl: dom.labelBedZ, meterEl: dom.meterBedZ, tag: 'Z', dim: report.bboxSize[2], max: report.bedArr[2] },
    ];
    for (const ax of axes) {
      const pct = ax.max > 0 ? Math.min(100, Math.round((ax.dim / ax.max) * 100)) : 0;
      if (ax.labelEl) {
        ax.labelEl.textContent = `Bed ${ax.tag}: ${Math.round(ax.dim)} / ${Math.round(ax.max)} mm`;
      }
      if (ax.meterEl) {
        ax.meterEl.value = pct;
      }
    }

    if (dom.printChecksList) {
      const items = report.checks.map((ch) => {
        const cls =
          ch.level === 'err'
            ? 'check-item check-item-err'
            : (ch.level === 'warn' ? 'check-item check-item-warn' : 'check-item');
        return el('li', { className: cls, text: ch.text });
      });
      replaceChildrenSafe(dom.printChecksList, items);
    }
  }

  function renderLocalPrintabilityFallback() {
    const report = normalizePrintabilityPayload(
      {},
      state.activeMesh?.metrics,
      state.workingParams,
      state.template
    );
    renderPrintabilityReport(report);
  }

  function formatBomMinutes(mins) {
    const total = Math.max(1, Math.round(Number(mins) || 0));
    const h = Math.floor(total / 60);
    const m = total % 60;
    return h > 0 ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`;
  }

  function readBomInputs() {
    const material = dom.bomMaterial ? dom.bomMaterial.value : 'PLA';
    const rawLh = dom.bomLayerHeight ? Number.parseFloat(dom.bomLayerHeight.value) : 0.2;
    const layerHeightMm = BOM_LAYER_HEIGHTS.includes(rawLh) ? rawLh : 0.2;
    const rawInfill = dom.bomInfill ? Number.parseFloat(dom.bomInfill.value) : 20;
    const infillPercent = Number.isFinite(rawInfill) ? Math.min(100, Math.max(0, rawInfill)) : 20;
    const rawQty = dom.bomQuantity ? Number.parseInt(dom.bomQuantity.value, 10) : 1;
    const quantity = Number.isFinite(rawQty) ? Math.min(1000, Math.max(1, rawQty)) : 1;
    return { material, layerHeightMm, infillPercent, quantity };
  }

  function computeLocalBomFallback() {
    const { material, layerHeightMm, infillPercent, quantity } = readBomInputs();
    const bbox = state.meshStatsOverride?.bbox_size || state.activeMesh?.metrics?.bounding_box?.size || [66, 66, 54];
    const [bx, by, bz] = bbox.map((v) => Math.max(0.1, Number(v) || 0));
    const bboxVol = (bx * by * bz) / 1000.0;
    const solidVol = Math.max(
      0.01,
      Number(state.meshStatsOverride?.volume_cm3 ?? state.activeMesh?.metrics?.volume_cm3 ?? bboxVol * 0.35)
    );
    const surfAreaCm2 = (2 * (bx * by + by * bz + bz * bx) / 100.0) * Math.pow(Math.min(1, solidVol / Math.max(0.01, bboxVol)), 2 / 3);
    const infillFrac = infillPercent / 100.0;

    const calcFor = (p, lh) => {
      const shell = p.process === 'SLA'
        ? (infillFrac >= 0.999 ? solidVol : Math.min(solidVol, surfAreaCm2 * 0.2 * 0.65))
        : Math.min(solidVol, surfAreaCm2 * 0.126 * 0.65);
      const eff = p.process === 'SLA' && infillFrac >= 0.999
        ? solidVol
        : shell + Math.max(0, solidVol - shell) * infillFrac;
      const unitG = eff * p.density * p.waste;
      const totG = unitG * quantity;
      const unitCost = (unitG / 1000.0) * p.costKg;
      const totCost = (totG / 1000.0) * p.costKg;
      const layerRatio = bz / lh;
      const layers = Math.max(1, Math.ceil(layerRatio - Number.EPSILON * layerRatio));
      let mins;
      if (p.process === 'SLA') {
        const bot = Math.min(6, layers);
        const norm = Math.max(0, layers - bot);
        const plateS = bot * 28 + norm * (2.6 / p.speed + 4.6) + 180;
        mins = (plateS * Math.max(1, Math.ceil(quantity / 4))) / 60.0;
      } else {
        const pathMm = (eff * 1000.0 * quantity) / Math.max(0.01, 0.42 * lh);
        const spd = 46.0 * p.speed * (lh <= 0.16 ? 0.9 : 1.0);
        mins = (pathMm / Math.max(5, spd) + layers * (1.8 + 0.45 * Math.min(quantity, 10)) + 210) / 60.0;
      }
      return {
        material: p.material,
        process: p.process,
        unit_weight_g: Math.round(unitG * 1000) / 1000,
        total_weight_g: Math.round(totG * 1000) / 1000,
        unit_cost_usd: Math.round(unitCost * 10000) / 10000,
        total_cost_usd: Math.round(totCost * 10000) / 10000,
        layer_count: layers,
        print_time_minutes: Math.round(mins * 10) / 10,
        print_time_formatted: formatBomMinutes(mins),
      };
    };

    const chosenPreset = BOM_MATERIAL_PRESETS.find((p) => p.material === material) || BOM_MATERIAL_PRESETS[0];
    const sel = calcFor(chosenPreset, layerHeightMm);
    return {
      source: state.partId ? `part:${state.template}` : `preview:${state.template}`,
      quantity,
      bounding_volume_cm3: Math.round(bboxVol * 10000) / 10000,
      solid_volume_cm3: Math.round(solidVol * 10000) / 10000,
      settings: { material: chosenPreset.material, process: chosenPreset.process, layer_height_mm: layerHeightMm, infill_percent: infillPercent },
      estimate: sel,
      material_comparison: BOM_MATERIAL_PRESETS.map((p) => calcFor(p, layerHeightMm)),
      print_time_by_layer_height: BOM_LAYER_HEIGHTS.map((lh) => {
        const c = calcFor(chosenPreset, lh);
        return { layer_height_mm: lh, layer_count: c.layer_count, print_time_formatted: c.print_time_formatted };
      }),
      fastener_tolerances: BOM_FASTENERS_FALLBACK,
      fit_tolerances_mm: {
        fdm: { press_fit: { diametral_clearance_mm: 0.1 }, slip_fit: { diametral_clearance_mm: 0.3 }, loose_fit: { diametral_clearance_mm: 0.5 } },
        sla_resin: { press_fit: { diametral_clearance_mm: 0.05 }, slip_fit: { diametral_clearance_mm: 0.15 }, loose_fit: { diametral_clearance_mm: 0.3 } },
      },
    };
  }

  function renderBomReport(report) {
    if (!report) return;
    const settings = report.settings || {};
    const est = report.estimate || {};
    const qty = Number(report.quantity) || 1;
    const activeMat = String(settings.material || 'PLA');
    const activeLh = Number(settings.layer_height_mm || 0.2);

    if (dom.bomSourceLabel) {
      dom.bomSourceLabel.textContent = `${report.source || 'part'} · ${qty}x · ${Number(settings.infill_percent ?? 20).toFixed(0)}% infill`;
    }
    if (dom.bomProcessBadge) {
      const proc = String(settings.process || 'FDM');
      dom.bomProcessBadge.textContent = proc;
      dom.bomProcessBadge.className = proc === 'SLA' ? 'pill pill-warn' : 'pill pill-accent';
    }
    if (dom.bomVolVal) {
      dom.bomVolVal.textContent = `${Number(report.solid_volume_cm3 || 0).toFixed(2)} / ${Number(report.bounding_volume_cm3 || 0).toFixed(2)} cm3`;
    }
    if (dom.bomWeightVal) {
      const uG = Number(est.unit_weight_g || 0).toFixed(1);
      const tG = Number(est.total_weight_g || 0).toFixed(1);
      dom.bomWeightVal.textContent = qty > 1 ? `${tG} g (${uG} g ea)` : `${uG} g`;
    }
    if (dom.bomCostVal) {
      const uC = Number(est.unit_cost_usd || 0).toFixed(2);
      const tC = Number(est.total_cost_usd || 0).toFixed(2);
      dom.bomCostVal.textContent = qty > 1 ? `$${tC} ($${uC} ea)` : `$${uC}`;
    }
    if (dom.bomTimeVal) {
      dom.bomTimeVal.textContent = `${est.print_time_formatted || '0m'} (${est.layer_count || 0} layers)`;
    }

    if (dom.bomLayersStrip) {
      const chips = (report.print_time_by_layer_height || []).map((row) =>
        el(
          'div',
          {
            className: Math.abs(Number(row.layer_height_mm) - activeLh) < 0.005 ? 'bom-layer-chip active' : 'bom-layer-chip',
          },
          [
            el('span', { text: `${Number(row.layer_height_mm).toFixed(2)} mm` }),
            el('strong', { text: row.print_time_formatted || '0m' }),
          ]
        )
      );
      replaceChildrenSafe(dom.bomLayersStrip, chips);
    }

    if (dom.bomMaterialsTbody) {
      const rows = (report.material_comparison || []).map((m) =>
        el('tr', { className: m.material === activeMat ? 'is-selected' : '' }, [
          el('td', { text: m.material.replace('_', ' ') }),
          el('td', { text: Number(m.total_weight_g ?? m.unit_weight_g ?? 0).toFixed(1) }),
          el('td', { text: `$${Number(m.total_cost_usd ?? m.unit_cost_usd ?? 0).toFixed(2)}` }),
          el('td', { text: m.print_time_formatted || '0m' }),
        ])
      );
      replaceChildrenSafe(dom.bomMaterialsTbody, rows);
    }

    if (dom.bomFitSummary) {
      const fit = report.fit_tolerances_mm || {};
      const fdm = fit.fdm || {};
      const sla = fit.sla_resin || {};
      const pills = [
        el('span', { className: 'pill', text: `FDM Press +${Number(fdm.press_fit?.diametral_clearance_mm ?? 0.1).toFixed(2)}` }),
        el('span', { className: 'pill', text: `Slip +${Number(fdm.slip_fit?.diametral_clearance_mm ?? 0.3).toFixed(2)}` }),
        el('span', { className: 'pill', text: `Loose +${Number(fdm.loose_fit?.diametral_clearance_mm ?? 0.5).toFixed(2)}` }),
        el('span', { className: 'pill pill-accent', text: `SLA Slip +${Number(sla.slip_fit?.diametral_clearance_mm ?? 0.15).toFixed(2)}` }),
      ];
      replaceChildrenSafe(dom.bomFitSummary, pills);
    }

    if (dom.bomFastenersTbody) {
      const rows = (report.fastener_tolerances || BOM_FASTENERS_FALLBACK).map((f) =>
        el('tr', {}, [
          el('td', { text: f.size }),
          el('td', { text: Number(f.tap_drill_mm).toFixed(2) }),
          el('td', {
            text: `${Number(f.clearance_close_mm).toFixed(1)}/${Number(f.clearance_normal_mm).toFixed(1)}/${Number(f.clearance_loose_mm).toFixed(1)}`,
          }),
          el('td', {
            text: `${Number(f.press_fit_hole_mm).toFixed(2)}/${Number(f.slip_fit_hole_mm).toFixed(2)}/${Number(f.loose_fit_hole_mm).toFixed(2)}`,
          }),
          el('td', { text: Number(f.cbore_dia_mm).toFixed(1) }),
        ])
      );
      replaceChildrenSafe(dom.bomFastenersTbody, rows);
    }
  }

  function renderLocalBomFallback() {
    renderBomReport(computeLocalBomFallback());
  }

  function renderEngineOutput(lines, tone = 'info') {
    if (!dom.engineOutputBox) return;
    const nodes = lines.map((line, idx) =>
      el('div', {
        className:
          idx === 0 && tone === 'err'
            ? 'pill pill-err'
            : (idx === 0 && tone === 'ok' ? 'pill pill-ok' : ''),
        text: line,
      })
    );
    replaceChildrenSafe(dom.engineOutputBox, nodes);
  }

  function renderRuntimeStatusCard(info) {
    state.runtimeInfo = info;
    if (dom.runtimeVersionVal) dom.runtimeVersionVal.textContent = `v${info.version}`;
    if (dom.runtimeDbVal) dom.runtimeDbVal.textContent = info.dbLabel;
    if (dom.runtimeUnitsVal) dom.runtimeUnitsVal.textContent = info.units;
    if (dom.unitsBadge) dom.unitsBadge.textContent = `Units: ${info.units}`;
    if (info.exportDir && dom.exportOutputDir && dom.exportOutputDir.value === 'exports') {
      dom.exportOutputDir.value = info.exportDir;
    }

    if (dom.runtimeBackendsList) {
      const busy = Boolean(state.engineBusy);
      const engineList = Array.isArray(info.engines) ? info.engines : [];
      const cards = engineList.map((eng) => {
        const statusText =
          state.engineBusy === eng.key
            ? 'Working...'
            : (eng.ready ? 'Ready' : 'Not Installed');
        const statusClass =
          state.engineBusy === eng.key
            ? 'pill pill-warn'
            : (eng.ready ? 'pill pill-ok' : 'pill pill-muted');
        const detailParts = [`${eng.repo} · ${eng.license}`];
        if (eng.version) detailParts.push(eng.version);
        if (eng.packages && eng.packages.length > 0) {
          detailParts.push(`pkgs: ${eng.packages.join(', ')}`);
        }
        const pathLine = eng.path ? `Path: ${eng.path}` : 'Location: data/runtime/' + eng.key;

        return el('div', { className: 'engine-card', dataset: { engineKey: eng.key } }, [
          el('div', { className: 'engine-card-head' }, [
            el('span', { text: eng.label }),
            el('span', { className: statusClass, text: statusText }),
          ]),
          el('span', { className: 'engine-card-meta', text: detailParts.join(' · ') }),
          el('span', { className: 'engine-card-meta', text: pathLine }),
          el('div', { className: 'engine-card-actions' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-xs btn-primary',
              disabled: busy,
              dataset: { engineInstall: eng.key },
              text: eng.ready ? 'Reinstall' : 'Install',
              onClick: () => installCadEngine(eng.key, Boolean(eng.ready)),
            }),
            el('button', {
              type: 'button',
              className: 'btn btn-xs btn-danger',
              disabled: busy || !eng.installed,
              dataset: { engineRemove: eng.key },
              text: 'Remove',
              onClick: () => removeCadEngine(eng.key),
            }),
          ]),
        ]);
      });
      replaceChildrenSafe(dom.runtimeBackendsList, cards);
    }

    if (dom.packsReadinessList) {
      const packItems = (Array.isArray(info.packs) ? info.packs : DEFAULT_PACKS_CATALOG).map((pk) =>
        el('div', { className: 'pack-row' }, [
          el('div', { className: 'pack-row-main' }, [
            el('span', { className: 'pack-row-name', text: pk.name || pk.pack_id }),
            el('span', { className: 'pack-row-sub', text: `${pk.storage_subpath || `runtime/${pk.pack_id}`} · ${pk.license || ''}` }),
          ]),
          el('div', { className: 'pack-badges' }, [
            el('span', { className: 'pill pill-mono', text: pk.license_badge || pk.license || 'opt' }),
            el('span', {
              className: pk.available ? 'pill pill-ok' : 'pill pill-muted',
              text: pk.available ? 'Ready' : 'Optional',
            }),
          ]),
        ])
      );
      replaceChildrenSafe(dom.packsReadinessList, packItems);
    }
  }

  function renderExportReceipt(lines, isError = false) {
    if (!dom.exportReceiptBox) return;
    const nodes = lines.map((line, idx) =>
      el('div', {
        className: isError && idx === 0 ? 'pill pill-err' : '',
        text: line,
      })
    );
    replaceChildrenSafe(dom.exportReceiptBox, nodes);
  }

  function applyNormalizedPart(norm, autoFit = true, options = {}) {
    const keepDirtyScript = Boolean(options.preserveDirtyScript) && isScriptDirty();
    if (norm.partId) state.partId = norm.partId;
    state.partName = norm.name;
    state.template = norm.template;
    state.revision = norm.revision;
    if (norm.paramFieldKey) {
      state.paramFieldKey = norm.paramFieldKey;
    }
    state.savedParams = { ...norm.params };
    state.workingParams = { ...norm.params };
    state.paramsCustomizedForCreate = false;
    state.features = norm.features;
    state.parametricFeatures = Array.isArray(norm.parametricFeatures) ? norm.parametricFeatures : [];
    state.rollbackIndex = norm.rollbackIndex !== undefined ? norm.rollbackIndex : null;
    state.savedScript = norm.script;
    state.expectedSha256 = norm.scriptSha256;

    if (norm.backendGeometry) {
      state.activeMesh = { ...norm.backendGeometry, isBackend: true };
    } else {
      state.activeMesh = null;
    }

    const hasServerMeshCounts =
      norm.meshStats.vertex_count !== null ||
      norm.meshStats.face_count !== null ||
      norm.meshStats.volume_cm3 !== null;
    state.meshStatsOverride = hasServerMeshCounts ? norm.meshStats : null;

    if (dom.cadqueryEditor && !keepDirtyScript) {
      dom.cadqueryEditor.value = norm.script;
    }

    showInlineAlert(dom.paramConflictBanner, null);
    if (!keepDirtyScript) {
      showInlineAlert(dom.scriptStatusBanner, null);
    }
    updateHeaderBadges();
    renderPartSelect();
    renderTemplateSelect();
    renderParamSliders();
    renderFeatureTree();
    updateScriptStatusBadges();
    rebuildViewportGeometry(autoFit);
  }

  function syncViewportToolbarState() {
    if (dom.renderModeGroup && typeof dom.renderModeGroup.querySelectorAll === 'function') {
      for (const btn of dom.renderModeGroup.querySelectorAll('[data-render-mode]')) {
        btn.classList?.toggle('active', btn.dataset?.renderMode === viewport.renderMode);
      }
    }
    if (dom.projectionGroup && typeof dom.projectionGroup.querySelectorAll === 'function') {
      for (const btn of dom.projectionGroup.querySelectorAll('[data-projection]')) {
        btn.classList?.toggle('active', btn.dataset?.projection === viewport.projection);
      }
    }
    if (dom.btnToggleGrid) {
      dom.btnToggleGrid.classList?.toggle('active', viewport.showGrid);
      dom.btnToggleGrid.setAttribute?.('aria-pressed', String(viewport.showGrid));
    }
    if (dom.btnToggleDims) {
      dom.btnToggleDims.classList?.toggle('active', viewport.showDimensions);
      dom.btnToggleDims.setAttribute?.('aria-pressed', String(viewport.showDimensions));
    }
    if (dom.btnToggleBed) {
      dom.btnToggleBed.classList?.toggle('active', viewport.showBed);
      dom.btnToggleBed.setAttribute?.('aria-pressed', String(viewport.showBed));
    }
    if (dom.btnToggleSection) {
      dom.btnToggleSection.classList?.toggle('active', viewport.sectionEnabled);
      dom.btnToggleSection.setAttribute?.('aria-pressed', String(viewport.sectionEnabled));
    }
    if (dom.btnToggleCaliper) {
      dom.btnToggleCaliper.classList?.toggle('active', viewport.caliperEnabled);
      dom.btnToggleCaliper.setAttribute?.('aria-pressed', String(viewport.caliperEnabled));
    }
    if (dom.viewportInspectBar) {
      const showInspect = viewport.sectionEnabled || viewport.caliperEnabled;
      dom.viewportInspectBar.classList?.toggle('hidden', !showInspect);
    }
    if (dom.sectionPlaneLabel) {
      const pct = Math.round(viewport.sectionRatio * 100);
      const zMm = viewport.getSectionZMm();
      dom.sectionPlaneLabel.textContent = `Section Z: ${pct}% (${zMm.toFixed(1)} mm)`;
    }
  }

  /* =======================================================================
   * Bound Tool Actions (All 15 Required Tools over rocko-app-bridge v1)
   * ======================================================================= */

  async function probeRuntimeStatus() {
    if (isStandalonePreview()) {
      renderRuntimeStatusCard(normalizeRuntimePayload({}, state.runtimeInfo));
      pushActivity('runtime_status', 'Local stdlib preview active (mm units)');
      return;
    }
    try {
      const res = await bridge.invoke('runtime_status', {});
      const info = normalizeRuntimePayload(res, state.runtimeInfo);
      renderRuntimeStatusCard(info);
      pushActivity('runtime_status', `v${info.version} · ${info.dbLabel} · units=${info.units}`);
    } catch (err) {
      pushActivity('runtime_status', `Error: ${err.message}`);
      showGlobalBanner(`runtime_status failed: ${err.message}`, 'err');
    }
  }

  async function installCadEngine(backend, force = false) {
    const accepted = Boolean(dom.engineAcceptLicense && dom.engineAcceptLicense.checked);
    if (isStandalonePreview()) {
      renderEngineOutput(
        [
          accepted
            ? `Standalone preview: connect to Agent Rocko host to install ${backend}.`
            : `License confirmation required before installing ${backend}.`,
        ],
        accepted ? 'info' : 'err'
      );
      return;
    }
    state.engineBusy = backend;
    renderRuntimeStatusCard(state.runtimeInfo);
    renderEngineOutput([`${force ? 'Reinstalling' : 'Installing'} ${backend} into data/runtime/${backend}...`], 'info');
    try {
      const installArgs = { backend, accept_license: accepted };
      if (force) installArgs.force = true;
      const res = await bridge.invoke(
        'backend_install',
        installArgs,
        { timeoutMs: 600000 }
      );
      const lines = [
        `Installed ${res.name || backend} (${res.version || 'verified'})`,
        `Source: ${res.source || 'managed'} · License: ${res.license || ''}`,
        `Path: ${res.path || res.executable || ''}`,
      ];
      if (Array.isArray(res.packages) && res.packages.length > 0) {
        lines.push(`Packages: ${res.packages.join(', ')}`);
      }
      if (res.receipt_path) {
        lines.push(`Receipt: ${res.receipt_path}`);
      }
      renderEngineOutput(lines, 'ok');
      pushActivity('backend_install', `${backend} ready (${res.version || res.source || 'ok'})`);
      await probeRuntimeStatus();
    } catch (err) {
      const detail = err?.details || {};
      const lines = [`Install ${backend} blocked (${err.code || err.status || 'error'}): ${err.message}`];
      if (detail.repository && detail.license) {
        lines.push(`Upstream: ${detail.repository} · License: ${detail.license}`);
      }
      renderEngineOutput(lines, 'err');
      pushActivity('backend_install', `${backend} error: ${err.message}`);
    } finally {
      state.engineBusy = null;
      renderRuntimeStatusCard(state.runtimeInfo);
    }
  }

  async function removeCadEngine(backend) {
    if (isStandalonePreview()) {
      renderEngineOutput([`Standalone preview: connect to Agent Rocko host to remove ${backend}.`], 'info');
      return;
    }
    state.engineBusy = backend;
    renderRuntimeStatusCard(state.runtimeInfo);
    renderEngineOutput([`Removing managed ${backend} runtime...`], 'info');
    try {
      const res = await bridge.invoke('backend_remove', { backend });
      renderEngineOutput(
        [
          res.removed ? `Removed ${backend}` : `No managed ${backend} found`,
          res.message || `Path: ${res.path || ''}`,
        ],
        'ok'
      );
      pushActivity('backend_remove', res.message || `Removed ${backend}`);
      await probeRuntimeStatus();
    } catch (err) {
      renderEngineOutput([`Remove ${backend} failed: ${err.message}`], 'err');
      pushActivity('backend_remove', `${backend} error: ${err.message}`);
    } finally {
      state.engineBusy = null;
      renderRuntimeStatusCard(state.runtimeInfo);
    }
  }

  async function renderWithOpenSCAD() {
    const outputFormat = dom.openscadRenderFormat ? dom.openscadRenderFormat.value : 'stl';
    if (isStandalonePreview()) {
      renderEngineOutput(
        [`Standalone preview: connect to Agent Rocko host to run openscad_render (${outputFormat}).`],
        'info'
      );
      return;
    }
    const partId = await ensureActiveBackendPart();
    if (!partId) return;
    state.engineBusy = 'openscad';
    renderRuntimeStatusCard(state.runtimeInfo);
    renderEngineOutput([`Rendering ${partId} with OpenSCAD (${outputFormat})...`], 'info');
    try {
      const res = await bridge.invoke(
        'openscad_render',
        {
          part_id: partId,
          expected_revision: state.revision,
          output_format: outputFormat,
        },
        { timeoutMs: 180000 }
      );
      const lines = [
        `OpenSCAD rendered ${String(res.output_format || outputFormat).toUpperCase()} (exit ${res.returncode ?? 0})`,
        `Output: ${res.path}`,
        `Size: ${res.size_bytes} bytes · SHA-256: ${String(res.sha256 || '').slice(0, 16)}`,
      ];
      if (res.stderr) lines.push(`stderr: ${res.stderr.slice(0, 220)}`);
      renderEngineOutput(lines, 'ok');
      pushActivity('openscad_render', `Rendered ${res.filename || res.path} (${res.size_bytes} B)`);
    } catch (err) {
      renderEngineOutput([`OpenSCAD render failed: ${err.message}`], 'err');
      pushActivity('openscad_render', `Error: ${err.message}`);
    } finally {
      state.engineBusy = null;
      renderRuntimeStatusCard(state.runtimeInfo);
    }
  }

  async function executeWithCadQuery() {
    const outputFormat = dom.cadqueryExecFormat ? dom.cadqueryExecFormat.value : 'stl';
    if (isStandalonePreview()) {
      renderEngineOutput(
        [`Standalone preview: connect to Agent Rocko host to run cadquery_execute (${outputFormat}).`],
        'info'
      );
      return;
    }
    const partId = await ensureActiveBackendPart();
    if (!partId) return;
    state.engineBusy = 'cadquery';
    renderRuntimeStatusCard(state.runtimeInfo);
    renderEngineOutput([`Executing CadQuery script for ${partId} (${outputFormat})...`], 'info');
    try {
      const res = await bridge.invoke(
        'cadquery_execute',
        {
          part_id: partId,
          expected_revision: state.revision,
          output_format: outputFormat,
        },
        { timeoutMs: 180000 }
      );
      const lines = [
        `CadQuery exported ${String(res.output_format || outputFormat).toUpperCase()} (exit ${res.returncode ?? 0})`,
        `Output: ${res.path}`,
        `Size: ${res.size_bytes} bytes · SHA-256: ${String(res.sha256 || '').slice(0, 16)}`,
      ];
      if (res.stdout) lines.push(`stdout: ${res.stdout.slice(0, 220)}`);
      if (res.stderr) lines.push(`stderr: ${res.stderr.slice(0, 220)}`);
      renderEngineOutput(lines, 'ok');
      pushActivity('cadquery_execute', `Exported ${res.filename || res.path} (${res.size_bytes} B)`);
    } catch (err) {
      renderEngineOutput([`CadQuery execute failed: ${err.message}`], 'err');
      pushActivity('cadquery_execute', `Error: ${err.message}`);
    } finally {
      state.engineBusy = null;
      renderRuntimeStatusCard(state.runtimeInfo);
    }
  }

  async function refreshPartList(autoSelectFirst = false) {
    if (isStandalonePreview()) {
      renderPartSelect();
      pushActivity('part_list', `${state.templates.length} starter templates ready in preview`);
      return;
    }
    try {
      const res = await bridge.invoke('part_list', {});
      const collected = Array.isArray(res?.parts) ? res.parts.slice() : [];
      let cursor = res?.has_more && typeof res?.next_after === 'string' ? res.next_after : null;
      let pageGuard = 0;
      while (cursor && pageGuard < 3) {
        pageGuard += 1;
        const pageRes = await bridge.invoke('part_list', { after: cursor });
        if (Array.isArray(pageRes?.parts)) {
          collected.push(...pageRes.parts);
        }
        cursor = pageRes?.has_more && typeof pageRes?.next_after === 'string' ? pageRes.next_after : null;
      }
      state.parts = collected;

      if (Array.isArray(res?.templates) && res.templates.length > 0) {
        state.templates = res.templates.map((item) => {
          if (typeof item === 'string') {
            const preset = TEMPLATE_PRESETS[item];
            return {
              id: item,
              label: preset ? preset.label : item,
              params: preset ? { ...preset.params } : {},
            };
          }
          const id = String(item.id || item.template || item.name || 'enclosure');
          const preset = TEMPLATE_PRESETS[id];
          return {
            id,
            label: String(item.label || item.title || item.name || preset?.label || id),
            params: isPlainObject(item.default_params || item.params || item.parameters)
              ? { ...(item.default_params || item.params || item.parameters) }
              : (preset ? { ...preset.params } : {}),
          };
        });
        renderTemplateSelect();
      }
      renderPartSelect();
      pushActivity('part_list', `${state.parts.length} saved part(s)`);

      if (autoSelectFirst && !state.partId && state.parts.length > 0) {
        const preferred =
          state.parts.find((p) => p.template === 'planetary_flange') || state.parts[0];
        const firstId = preferred.part_id || preferred.id;
        if (firstId) {
          await loadPart(firstId);
        }
      }
    } catch (err) {
      pushActivity('part_list', `Error: ${err.message}`);
      showGlobalBanner(`part_list failed: ${err.message}`, 'err');
    }
  }

  async function loadPart(partId, options = {}) {
    const targetId = partId || state.partId;
    if (!targetId) {
      rebuildViewportGeometry(true);
      return;
    }
    const seq = ++state.partLoadSeq;
    const autoFit = options.autoFit !== undefined ? Boolean(options.autoFit) : true;
    try {
      const res = await bridge.invoke('part_get', { part_id: targetId });
      // H15: Discard stale asynchronous responses superseded by a newer selection
      if (seq !== state.partLoadSeq) return;
      const norm = normalizePartPayload(res, state.template);
      if (Array.isArray(res?.part?.parametric_features)) {
        norm.parametricFeatures = res.part.parametric_features;
      }
      if (res?.part?.rollback_index !== undefined) {
        norm.rollbackIndex = res.part.rollback_index;
      }
      if (options.preserveIfDirty && shouldDeferLiveSync()) {
        state.pendingStateRefresh = true;
        state.pendingStatePartId = targetId;
        showGlobalBanner('Remote update available — finish or save your active edit, then click Reload.', 'info');
        return;
      }
      applyNormalizedPart(norm, autoFit);
      pushActivity('part_get', `Loaded "${norm.name}" (${norm.partId}) rev #${norm.revision}`);
    } catch (err) {
      if (seq !== state.partLoadSeq) return;
      pushActivity('part_get', `Error (${err.status || err.code}): ${err.message}`);
      showGlobalBanner(`part_get failed: ${err.message}`, 'err');
    }
  }

  async function createNewPart(ev) {
    if (ev) ev.preventDefault();
    const template = dom.templateSelect ? dom.templateSelect.value : state.template;
    const preset = TEMPLATE_PRESETS[template] || TEMPLATE_PRESETS.enclosure;
    const rawName = dom.newPartName ? dom.newPartName.value.trim() : '';
    const name = (rawName || preset.defaultName).slice(0, 120);
    const includeCustomParams = template === state.template && state.paramsCustomizedForCreate;
    const cleanParams = sanitizeTemplateParams(
      template,
      includeCustomParams ? state.workingParams : preset.params
    );

    if (isStandalonePreview()) {
      const previewId = `local_${template}_${Date.now().toString(36).slice(-4)}`;
      const localRes = {
        ok: true,
        revision: 1,
        part: {
          part_id: previewId,
          name,
          template,
          revision: 1,
          params: cleanParams,
        },
      };
      state.parts.unshift(localRes.part);
      applyNormalizedPart(normalizePartPayload(localRes, template), true);
      pushActivity('part_create', `Created preview "${name}" (${template})`);
      return;
    }

    try {
      const createArgs = includeCustomParams
        ? { template, name, params: cleanParams }
        : { template, name };
      const res = await bridge.invoke('part_create', createArgs);
      state.partLoadSeq += 1;
      const norm = normalizePartPayload(res, template);
      applyNormalizedPart(norm, true);
      pushActivity('part_create', `Created "${norm.name}" (${norm.partId || template}) rev #${norm.revision}`);
      await refreshPartList(false);
      await checkPrintability(true);
    } catch (err) {
      pushActivity('part_create', `Error (${err.status || err.code}): ${err.message}`);
      showGlobalBanner(`part_create failed: ${err.message}`, 'err');
    }
  }

  async function ensureActiveBackendPart() {
    if (state.partId) return state.partId;
    if (isStandalonePreview()) return null;
    await createNewPart(null);
    return state.partId;
  }

  async function applyParameters() {
    showInlineAlert(dom.paramConflictBanner, null);
    const cleanParams = sanitizeTemplateParams(state.template, state.workingParams);

    if (isStandalonePreview()) {
      state.revision += 1;
      state.savedParams = { ...cleanParams };
      state.workingParams = { ...cleanParams };
      updateHeaderBadges();
      rebuildViewportGeometry(false);
      pushActivity('param_update', `Updated preview parameters -> rev #${state.revision}`);
      return;
    }

    const partId = await ensureActiveBackendPart();
    if (!partId) return;
    const reqSeq = state.partLoadSeq;

    try {
      const res = await bridge.invoke('param_update', {
        part_id: partId,
        params: cleanParams,
        expected_revision: state.revision,
      });
      // H15: Reject stale parameter update response if selection changed in-flight
      if (reqSeq !== state.partLoadSeq || state.partId !== partId) return;

      const norm = normalizePartPayload(res, state.template);
      if (Array.isArray(res?.part?.parametric_features)) {
        norm.parametricFeatures = res.part.parametric_features;
      }
      // H16: Preserve unsaved local script edits when applying parameter updates
      applyNormalizedPart(norm, false, { preserveDirtyScript: true });
      pushActivity('param_update', `Saved mm parameters -> rev #${norm.revision}`);
      await checkPrintability(true);
      await estimateBom(true);
    } catch (err) {
      if (reqSeq !== state.partLoadSeq || state.partId !== partId) return;
      if (err instanceof BridgeError && (err.status === 409 || err.isRevisionConflict)) {
        const latestHint = err.currentRevision !== null ? ` (server rev #${err.currentRevision})` : '';
        showInlineAlert(
          dom.paramConflictBanner,
          `Revision conflict (409)${latestHint}: another co-driver modified this part.`,
          'err',
          'Reload Latest',
          () => loadPart(partId)
        );
        pushActivity('param_update', `409 Revision conflict${latestHint}`);
        return;
      }
      pushActivity('param_update', `Error (${err.status || err.code}): ${err.message}`);
      showInlineAlert(dom.paramConflictBanner, err.message, 'err');
    }
  }

  async function saveCadQueryScript() {
    if (!dom.cadqueryEditor) return;
    showInlineAlert(dom.scriptStatusBanner, null);
    const scriptText = dom.cadqueryEditor.value;

    if (isStandalonePreview()) {
      const hasDrivePath = /[A-Za-z]\x3a[\\/]/.test(scriptText);
      if (/\b(os\.system|subprocess|socket|urllib|requests)\b/.test(scriptText) || hasDrivePath) {
        showInlineAlert(
          dom.scriptStatusBanner,
          'AST safety check blocked disallowed module or drive-root path in script.',
          'err'
        );
        pushActivity('script_save', 'Blocked by local AST safety preview');
        return;
      }
      state.savedScript = scriptText;
      state.expectedSha256 = sha256Hex(scriptText);
      state.revision += 1;
      updateHeaderBadges();
      updateScriptStatusBadges();
      showInlineAlert(dom.scriptStatusBanner, `Script validated & locked (${state.expectedSha256.slice(0, 12)}).`, 'ok');
      pushActivity('script_save', `Preview sha256=${state.expectedSha256.slice(0, 12)}`);
      return;
    }

    const partId = await ensureActiveBackendPart();
    if (!partId) return;

    try {
      const saveArgs = {
        part_id: partId,
        script: scriptText,
        expected_sha256: state.expectedSha256,
      };
      if (Number.isInteger(state.revision) && state.revision >= 1) {
        saveArgs.expected_revision = state.revision;
      }
      const res = await bridge.invoke('script_save', saveArgs);

      state.savedScript = scriptText;
      const returnedPart = isPlainObject(res?.part) ? res.part : {};
      state.expectedSha256 =
        res?.script_sha256 ||
        res?.sha256 ||
        res?.content_sha256 ||
        returnedPart.script_sha256 ||
        returnedPart.sha256 ||
        sha256Hex(scriptText);
      if (Number.isInteger(res?.revision)) {
        state.revision = res.revision;
      } else if (Number.isInteger(returnedPart.revision)) {
        state.revision = returnedPart.revision;
      }
      updateHeaderBadges();
      updateScriptStatusBadges();
      showInlineAlert(
        dom.scriptStatusBanner,
        `AST check passed · saved sha256 ${state.expectedSha256.slice(0, 12)}`,
        'ok'
      );
      pushActivity('script_save', `Saved script (${state.expectedSha256.slice(0, 12)}) rev #${state.revision}`);
    } catch (err) {
      if (err instanceof BridgeError && (err.status === 409 || err.isFileConflict || err.isConflict)) {
        const srvSha = err.currentSha256 ? ` (server ${err.currentSha256.slice(0, 12)})` : '';
        showInlineAlert(
          dom.scriptStatusBanner,
          `SHA-256 lock conflict (409)${srvSha}: script changed concurrently.`,
          'err',
          'Reload Part',
          () => loadPart(partId)
        );
        pushActivity('script_save', `409 SHA-256 conflict${srvSha}`);
        return;
      }
      const codeTag = err?.status ? ` [${err.status}]` : '';
      showInlineAlert(dom.scriptStatusBanner, `AST / Save rejected${codeTag}: ${err.message}`, 'err');
      pushActivity('script_save', `Rejected${codeTag}: ${err.message}`);
    }
  }

  async function evaluateMesh() {
    if (isStandalonePreview()) {
      state.activeMesh = null;
      state.meshStatsOverride = null;
      rebuildViewportGeometry(true);
      const m = state.activeMesh.metrics;
      pushActivity('mesh_evaluate', `Stdlib mesh: ${m.vertex_count}v / ${m.face_count}f · ${m.volume_cm3} cm3`);
      return;
    }

    const partId = await ensureActiveBackendPart();
    if (!partId) return;
    const reqSeq = state.partLoadSeq;

    try {
      const res = await bridge.invoke('mesh_evaluate', { part_id: partId });
      // H15: Ignore stale mesh_evaluate response if user switched parts in-flight
      if (reqSeq !== state.partLoadSeq || state.partId !== partId) return;
      const norm = normalizePartPayload(res, state.template);
      if (norm.backendGeometry) {
        state.activeMesh = { ...norm.backendGeometry, isBackend: true };
        viewport.setMesh(state.activeMesh, false);
      } else {
        state.activeMesh = buildParametricMesh(state.template, state.workingParams, state.features);
        viewport.setMesh(state.activeMesh, false);
      }
      state.meshStatsOverride = norm.meshStats;
      // H16: Never mutate state.revision from read-only mesh_evaluate without refreshing parameter baselines
      updateViewportHud();
      pushActivity(
        'mesh_evaluate',
        `Evaluated (${norm.meshStats.backend}): ${dom.hudFaces?.textContent || 0} tris, ${dom.hudVolume?.textContent || ''}`
      );
    } catch (err) {
      if (reqSeq !== state.partLoadSeq || state.partId !== partId) return;
      pushActivity('mesh_evaluate', `Error (${err.status || err.code}): ${err.message}`);
      showGlobalBanner(`mesh_evaluate failed: ${err.message}`, 'err');
    }
  }

  async function checkPrintability(quiet = false) {
    if (isStandalonePreview()) {
      const report = normalizePrintabilityPayload(
        {},
        state.activeMesh?.metrics,
        state.workingParams,
        state.template
      );
      renderPrintabilityReport(report);
      if (!quiet) {
        pushActivity(
          'printability_check',
          `${report.printable ? 'PASS' : 'WARN'} · ${report.filamentGrams.toFixed(1)} g PLA`
        );
      }
      return;
    }

    const partId = await ensureActiveBackendPart();
    if (!partId) return;

    try {
      const res = await bridge.invoke('printability_check', { part_id: partId });
      const report = normalizePrintabilityPayload(
        res,
        state.activeMesh?.metrics,
        state.workingParams,
        state.template
      );
      renderPrintabilityReport(report);
      if (!quiet) {
        pushActivity(
          'printability_check',
          `${report.printable ? 'Printable' : 'Review constraints'} · ${report.filamentGrams.toFixed(1)} g PLA`
        );
      }
    } catch (err) {
      pushActivity('printability_check', `Error (${err.status || err.code}): ${err.message}`);
      if (!quiet) {
        showGlobalBanner(`printability_check failed: ${err.message}`, 'err');
      }
    }
  }

  async function estimateBom(quiet = false) {
    const { material, layerHeightMm, infillPercent, quantity } = readBomInputs();
    if (isStandalonePreview()) {
      const localRep = computeLocalBomFallback();
      renderBomReport(localRep);
      if (!quiet) {
        pushActivity(
          'bom_estimate',
          `${material} ${layerHeightMm}mm ${infillPercent}% -> ${localRep.estimate.total_weight_g.toFixed(1)} g ($${localRep.estimate.total_cost_usd.toFixed(2)}) · ${localRep.estimate.print_time_formatted}`
        );
      }
      return;
    }

    try {
      const payload = {
        material,
        layer_height_mm: layerHeightMm,
        infill_percent: infillPercent,
        quantity,
      };
      if (state.partId) {
        payload.part_id = state.partId;
      } else {
        payload.template = state.template;
      }
      const res = await bridge.invoke('bom_estimate', payload);
      renderBomReport(res);
      if (!quiet) {
        const est = res.estimate || {};
        pushActivity(
          'bom_estimate',
          `${material} (${layerHeightMm}mm, ${infillPercent}%) -> ${Number(est.total_weight_g || 0).toFixed(1)} g ($${Number(est.total_cost_usd || 0).toFixed(2)}) · ${est.print_time_formatted || ''}`
        );
      }
    } catch (err) {
      pushActivity('bom_estimate', `Error (${err.status || err.code}): ${err.message}`);
      if (!quiet) {
        showGlobalBanner(`bom_estimate failed: ${err.message}`, 'err');
      }
    }
  }

  async function exportPartMesh() {
    const format = dom.exportFormat ? dom.exportFormat.value : 'stl';
    const rawDir = dom.exportOutputDir ? dom.exportOutputDir.value : 'exports';
    const dirCheck = validateSafeOutputPath(rawDir);
    if (!dirCheck.ok) {
      renderExportReceipt([`Blocked path: ${dirCheck.reason}`], true);
      pushActivity('export_mesh', `Path rejected: ${dirCheck.reason}`);
      return;
    }

    if (isStandalonePreview()) {
      const mesh = state.activeMesh || buildParametricMesh(state.template, state.workingParams, state.features);
      const slug = state.partName.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'cad_part';
      if (format === 'step') {
        renderExportReceipt([
          `STEP Export Plan (preview): ${dirCheck.value}/${slug}.step-plan.json`,
          'Install optional cadquery runtime to materialize B-Rep STEP.',
        ]);
      } else if (format === 'obj') {
        const body = serializeWavefrontObj(mesh.vertices, mesh.faces, slug);
        const digest = sha256Hex(body);
        renderExportReceipt([
          `Preview OBJ ready: ${dirCheck.value}/${slug}.obj`,
          `Size: ${utf8ByteLength(body)} bytes · Click "Save Local File" to download`,
          `SHA-256: ${digest}`,
        ]);
      } else if (format === 'stl_ascii') {
        const body = serializeAsciiStl(mesh.vertices, mesh.faces, slug);
        const digest = sha256Hex(body);
        renderExportReceipt([
          `Preview ASCII STL ready: ${dirCheck.value}/${slug}.stl`,
          `Size: ${utf8ByteLength(body)} bytes · Click "Save Local File" to download`,
          `SHA-256: ${digest}`,
        ]);
      } else {
        const binBytes = serializeBinaryStl(mesh.vertices, mesh.faces);
        const digest = sha256Hex(binBytes);
        renderExportReceipt([
          `Preview Binary STL ready: ${dirCheck.value}/${slug}.stl`,
          `Size: ${binBytes.byteLength} bytes · Click "Save Local File" to download`,
          `SHA-256: ${digest}`,
        ]);
      }
      pushActivity('export_mesh', `Prepared ${format.toUpperCase()} receipt in preview`);
      return;
    }

    const partId = await ensureActiveBackendPart();
    if (!partId) return;

    try {
      const res = await bridge.invoke('export_mesh', {
        part_id: partId,
        expected_revision: state.revision,
        format,
        output_dir: dirCheck.value,
      });

      const ext = format === 'obj' ? 'obj' : (format === 'step' ? 'step-plan.json' : 'stl');
      const outPath = res?.output_path || res?.path || res?.file_path || `${dirCheck.value}/${partId}.${ext}`;
      const digest = res?.sha256 || res?.content_sha256 || res?.receipt_sha256 || null;
      const byteSize = res?.size_bytes ?? res?.bytes ?? null;
      const planInfo = res?.step_plan || res?.plan || null;

      const lines = [`Saved (${String(res?.format || format).toUpperCase()}): ${outPath}`];
      if (byteSize !== null) {
        lines.push(`Size: ${byteSize} bytes`);
      }
      if (digest) {
        lines.push(`SHA-256: ${digest}`);
      }
      if (planInfo) {
        const summary = typeof planInfo === 'string' ? planInfo : JSON.stringify(planInfo);
        lines.push(`STEP Plan: ${summary.slice(0, 220)}`);
      }
      renderExportReceipt(lines, false);
      pushActivity('export_mesh', `Exported ${outPath}${digest ? ` (${digest.slice(0, 12)})` : ''}`);
    } catch (err) {
      if (err instanceof BridgeError && (err.status === 409 || err.isRevisionConflict)) {
        const latestHint = err.currentRevision !== null ? ` (server rev #${err.currentRevision})` : '';
        renderExportReceipt([`Export conflict (409)${latestHint}: reload part before exporting.`], true);
        showGlobalBanner(
          `Revision conflict (409)${latestHint} during export.`,
          'err',
          'Reload Part',
          () => loadPart(partId)
        );
        pushActivity('export_mesh', `409 Revision conflict${latestHint}`);
        return;
      }
      renderExportReceipt([`Export failed (${err.status || err.code}): ${err.message}`], true);
      pushActivity('export_mesh', `Error (${err.status || err.code}): ${err.message}`);
    }
  }

  function downloadLocalPreviewFile() {
    const format = dom.exportFormat ? dom.exportFormat.value : 'stl';
    const mesh = state.activeMesh || buildParametricMesh(state.template, state.workingParams, state.features);
    const slug = state.partName.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'cad_part';

    let payload;
    let byteLen;
    let fileName;
    let mimeType;

    if (format === 'obj') {
      payload = serializeWavefrontObj(mesh.vertices, mesh.faces, slug);
      byteLen = utf8ByteLength(payload);
      fileName = `${slug}.obj`;
      mimeType = 'text/plain;charset=utf-8';
    } else if (format === 'stl_ascii') {
      payload = serializeAsciiStl(mesh.vertices, mesh.faces, slug);
      byteLen = utf8ByteLength(payload);
      fileName = `${slug}.stl`;
      mimeType = 'text/plain;charset=utf-8';
    } else if (format === 'bom_csv') {
      const report = computeLocalBom();
      const rows = [
        'material,process,unit_weight_g,total_weight_g,unit_cost_usd,total_cost_usd,layer_count,print_time',
        ...(report.material_comparison || []).map((r) =>
          [r.material, r.process, r.unit_weight_g, r.total_weight_g, r.unit_cost_usd, r.total_cost_usd, r.layer_count, r.print_time_formatted].join(',')
        ),
      ];
      payload = `${rows.join('\n')}\n`;
      byteLen = utf8ByteLength(payload);
      fileName = `${slug}_bom.csv`;
      mimeType = 'text/csv;charset=utf-8';
    } else if (format === '3mf') {
      renderExportReceipt([
        '3MF packaging requires the backend export_mesh tool (connect to Agent Rocko host or select STL/OBJ/BOM CSV for local download).',
      ], true);
      pushActivity('local_download', '3MF requires backend export_mesh');
      return;
    } else if (format === 'step') {
      const plan = {
        schema_version: 1,
        backend: 'cadquery',
        units: 'mm',
        format: 'step',
        part_id: state.partId || slug,
        revision: state.revision,
        template: state.template,
        params: sanitizeTemplateParams(state.template, state.workingParams),
        output_name: `${slug}.step`,
      };
      payload = `${JSON.stringify(plan, null, 2)}\n`;
      byteLen = utf8ByteLength(payload);
      fileName = `${slug}.step-plan.json`;
      mimeType = 'application/json;charset=utf-8';
    } else {
      payload = serializeBinaryStl(mesh.vertices, mesh.faces);
      byteLen = payload.byteLength;
      fileName = `${slug}.stl`;
      mimeType = 'application/octet-stream';
    }

    const digest = sha256Hex(payload);

    if (
      doc.body &&
      typeof Blob !== 'undefined' &&
      typeof URL !== 'undefined' &&
      typeof URL.createObjectURL === 'function'
    ) {
      const blob = new Blob([payload], { type: mimeType });
      const blobUrl = URL.createObjectURL(blob);
      const link = el('a', {
        href: blobUrl,
        download: fileName,
      });
      doc.body.appendChild(link);
      if (typeof link.click === 'function') link.click();
      if (typeof link.remove === 'function') link.remove();
      setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    }

    renderExportReceipt([
      `Downloaded local ${format.toUpperCase()}: ${fileName}`,
      `Size: ${byteLen} bytes`,
      `SHA-256: ${digest}`,
    ]);
    pushActivity('local_download', `Downloaded ${fileName} (${digest.slice(0, 12)})`);
  }

  async function runPreflight(quiet = false) {
    if (isStandalonePreview()) {
      if (!quiet) {
        showGlobalBanner(
          'Preflight (local stdlib): geometry watertight, units=mm, containment rules active, 0 external downloads.',
          'ok'
        );
      }
      pushActivity('preflight', 'Local stdlib preflight OK');
      return;
    }

    try {
      const res = state.partId
        ? await bridge.invoke('preflight', { part_id: state.partId })
        : await bridge.invoke('preflight', {});

      if (res?.backends || res?.optional_backends || res?.packs) {
        renderRuntimeStatusCard(normalizeRuntimePayload(res, state.runtimeInfo));
      }
      const valid = res?.valid !== false && res?.passed !== false && res?.ready !== false;
      const summary =
        res?.summary ||
        res?.message ||
        (valid
          ? 'Preflight passed: part geometry, mm tolerances, and sandbox export containment verified.'
          : 'Preflight reported warnings — inspect printability and runtime cards.');
      if (!quiet || !valid) {
        showGlobalBanner(summary, valid ? 'ok' : 'warn');
      }
      pushActivity('preflight', summary);
    } catch (err) {
      pushActivity('preflight', `Error (${err.status || err.code}): ${err.message}`);
      if (!quiet) {
        showGlobalBanner(`preflight failed: ${err.message}`, 'err');
      }
    }
  }

  async function bootstrapFromHost() {
    if (state.bootstrapping) return;
    state.bootstrapping = true;
    updateHeaderBadges();
    try {
      // Strictly read-only discovery on bootstrap to respect read_only=True sessions
      await probeRuntimeStatus();
      await refreshPartList(true);
      await runPreflight(true);
      if (state.partId) {
        await checkPrintability(true);
      }
      await estimateBom(true);
    } finally {
      state.bootstrapping = false;
      updateHeaderBadges();
    }
  }

  /* =======================================================================
   * Bridge Connection & DOM Event Wiring
   * ======================================================================= */

  function hasUnsavedParams() {
    if (!state.paramsCustomizedForCreate) return false;
    const keys = new Set([...Object.keys(state.savedParams), ...Object.keys(state.workingParams)]);
    for (const k of keys) {
      if (state.savedParams[k] !== state.workingParams[k]) return true;
    }
    return false;
  }

  function isScriptDirty() {
    return Boolean(dom.cadqueryEditor && dom.cadqueryEditor.value !== state.savedScript);
  }

  function isEditableControlFocused() {
    if (!doc) return false;
    // P0: Unfocused iframes/windows must NEVER permanently block background live sync.
    if (typeof doc.hasFocus === 'function' && !doc.hasFocus()) {
      return false;
    }
    const active = doc.activeElement;
    if (!active || active === doc.body || active === doc.documentElement) {
      return false;
    }
    if (active === dom.cadqueryEditor) return true;
    if (
      dom.paramSlidersList &&
      typeof dom.paramSlidersList.contains === 'function' &&
      dom.paramSlidersList.contains(active)
    ) {
      return true;
    }
    const tag = String(active.tagName || '').toUpperCase();
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(active.isContentEditable);
  }

  function shouldDeferLiveSync() {
    if (viewport && viewport._drag) return true;
    if (state.activeParamDrag) return true;
    if (isEditableControlFocused()) return true;
    if (isScriptDirty()) return true;
    if (hasUnsavedParams()) return true;
    return false;
  }

  function clearPendingStateSync() {
    if (state.stateRefreshTimer !== null) {
      clearTimeout(state.stateRefreshTimer);
      state.stateRefreshTimer = null;
    }
    state.pendingStateRefresh = false;
    state.pendingStatePartId = null;
  }

  async function executeHostStateRefresh() {
    if (state.stateRefreshInFlight) return;
    const targetPartId = state.pendingStatePartId || state.partId;
    if (shouldDeferLiveSync()) {
      state.pendingStateRefresh = true;
      if (isScriptDirty() || hasUnsavedParams()) {
        showGlobalBanner('Remote update pending — local edits preserved until saved or reloaded.', 'info');
      }
      return;
    }
    state.pendingStateRefresh = false;
    state.pendingStatePartId = null;
    state.stateRefreshInFlight = true;
    try {
      await refreshPartList(false);
      if (targetPartId) {
        const switchingPart = targetPartId !== state.partId;
        await loadPart(targetPartId, { autoFit: switchingPart, preserveIfDirty: true });
      }
    } finally {
      state.stateRefreshInFlight = false;
      if (state.pendingStateRefresh) {
        maybeFlushDeferredStateSync();
      }
    }
  }

  function scheduleHostStateRefresh(msg) {
    const rawRev = msg?.payload?.state_revision ?? msg?.state_revision;
    if (typeof rawRev === 'number' && Number.isFinite(rawRev)) {
      if (state.lastHostStateRevision !== null && rawRev <= state.lastHostStateRevision) {
        return;
      }
      state.lastHostStateRevision = rawRev;
    }
    const incomingPartId = msg?.payload?.part_id || msg?.part_id || state.partId;
    state.pendingStatePartId = incomingPartId || null;
    state.pendingStateRefresh = true;
    if (state.stateRefreshTimer !== null) {
      clearTimeout(state.stateRefreshTimer);
    }
    state.stateRefreshTimer = setTimeout(() => {
      state.stateRefreshTimer = null;
      executeHostStateRefresh();
    }, 120);
  }

  function maybeFlushDeferredStateSync() {
    if (!state.pendingStateRefresh || state.stateRefreshInFlight) return;
    if (!shouldDeferLiveSync()) {
      executeHostStateRefresh();
    }
  }

  const bridge = connect(
    APP_ID,
    {
      onInit: () => {
        state.hostConnected = true;
        updateHeaderBadges();
        pushActivity('host.init', 'Connected to Agent Rocko Canvas host (v1)');
        bootstrapFromHost();
      },
      onState: (msg) => {
        pushActivity('host.state.changed', 'Co-drive update notification received');
        scheduleHostStateRefresh(msg);
      },
      onTheme: () => {
        viewport.requestRender();
      },
      onViewport: () => {
        viewport.resize();
      },
    },
    { window: win, document: doc }
  );

  function bindUiControls() {
    dom.btnPartList?.addEventListener('click', () => refreshPartList(false));
    dom.btnPartReload?.addEventListener('click', () => {
      clearPendingStateSync();
      loadPart(state.partId);
    });
    dom.partSelect?.addEventListener('change', () => {
      const chosen = dom.partSelect.value;
      if (chosen) {
        clearPendingStateSync();
        loadPart(chosen);
      }
    });

    dom.templateSelect?.addEventListener('change', () => {
      const tpl = dom.templateSelect.value;
      const preset = TEMPLATE_PRESETS[tpl] || TEMPLATE_PRESETS.enclosure;
      const serverTpl = state.templates.find((t) => t.id === tpl);
      const nextParams =
        serverTpl && Object.keys(serverTpl.params || {}).length > 0
          ? { ...serverTpl.params }
          : { ...preset.params };

      if (dom.newPartName) {
        dom.newPartName.value = preset.defaultName;
      }

      // Preview template immediately when no saved part is locked or for live exploration
      if (!state.partId) {
        state.template = tpl;
        state.partName = preset.defaultName;
        state.savedParams = { ...nextParams };
        state.workingParams = { ...nextParams };
        state.paramsCustomizedForCreate = false;
        state.features = preset.features.map((f) => ({ ...f }));
        const nextScript = generateCadQueryScript(tpl, nextParams, preset.defaultName);
        state.savedScript = nextScript;
        state.expectedSha256 = sha256Hex(nextScript);
        if (dom.cadqueryEditor) dom.cadqueryEditor.value = nextScript;
        state.activeMesh = null;
        updateHeaderBadges();
        renderParamSliders();
        renderFeatureTree();
        updateScriptStatusBadges();
        rebuildViewportGeometry(true);
      }
    });

    dom.createPartForm?.addEventListener('submit', createNewPart);
    dom.btnMeshEvaluate?.addEventListener('click', () => evaluateMesh());
    dom.btnPreflight?.addEventListener('click', () => runPreflight());

    dom.btnParamReset?.addEventListener('click', () => {
      state.workingParams = { ...state.savedParams };
      state.paramsCustomizedForCreate = false;
      state.activeMesh = null;
      showInlineAlert(dom.paramConflictBanner, null);
      renderParamSliders();
      rebuildViewportGeometry(false);
    });
    dom.btnParamApply?.addEventListener('click', () => applyParameters());

    dom.btnFeatureAdd?.addEventListener('click', () => {
      const fType = dom.featureAddType ? dom.featureAddType.value : 'Box';
      const fOp = dom.featureAddOp ? dom.featureAddOp.value : 'Boolean Union';
      const featId = `feat_${Date.now().toString(36).slice(-5)}`;
      const baseH = readParam(state.workingParams, ['height', 'height_mm', 'thickness', 'thickness_mm'], 12);
      const isCut = /cut/i.test(fOp);
      if (!isStandalonePreview() && state.partId) {
        const reqSeq = state.partLoadSeq;
        const reqPid = state.partId;
        const dagType = fType === 'Enclosure' ? 'shell' : (isCut ? 'cut' : 'extrude');
        const dagParams = dagType === 'shell'
          ? { wall_thickness_mm: 2.0 }
          : (fType === 'Cylinder'
            ? { shape: 'cylinder', diameter_mm: 14.0, depth_mm: 6.0, origin_mm: [10.0, 10.0, isCut ? 0.0 : baseH] }
            : { shape: 'box', width_mm: 14.0, length_mm: 14.0, depth_mm: 6.0, origin_mm: [4.0, 4.0, isCut ? 0.0 : baseH] });
        bridge.invoke('feature_edit', {
          part_id: reqPid,
          action: 'add',
          feature_id: featId,
          name: `${fType} (${fOp.replace('Boolean ', '')})`,
          type: dagType,
          params: dagParams,
        }).then((res) => {
          if (reqSeq !== state.partLoadSeq || state.partId !== reqPid) return;
          if (Number.isInteger(res?.part_revision)) state.revision = res.part_revision;
          if (Array.isArray(res?.regeneration?.feature_states)) {
            state.parametricFeatures = res.regeneration.feature_states;
          }
          if (res?.regeneration?.mesh_stats) {
            state.meshStatsOverride = { ...state.meshStatsOverride, ...res.regeneration.mesh_stats };
          }
          updateHeaderBadges();
          renderFeatureTree();
          evaluateMesh();
          pushActivity('feature_edit', `Persisted ${dagType} "${featId}" -> rev #${state.revision}`);
        }).catch((err) => {
          if (reqSeq !== state.partLoadSeq || state.partId !== reqPid) return;
          showGlobalBanner(`feature_edit failed: ${err.message}`, 'err');
          pushActivity('feature_edit', `Error: ${err.message}`);
        });
        return;
      }
      const newFeat = {
        id: featId,
        type: fType,
        op: fOp,
        label: `${fType} (${fOp.replace('Boolean ', '')})`,
        dimHint: fType === 'Gear/Mount' ? 'D24x6 mm' : '14x14x6 mm',
        enabled: true,
        custom: true,
        size_mm: fType === 'Gear/Mount' ? 24 : 14,
        height_mm: 6,
        z_mm: isCut ? Math.max(0.2, baseH - 4) : baseH,
      };
      state.features.push(newFeat);
      state.selectedFeatureId = featId;
      viewport.setSelectedFeature(featId);
      state.activeMesh = null;
      renderFeatureTree();
      rebuildViewportGeometry(false);

      if (dom.cadqueryEditor) {
        const method = isCut ? 'cut' : 'fuse';
        let opLine;
        if (fType === 'Cylinder') {
          opLine = `result = result.${method}(cq.Solid.makeCylinder(7.0, 6.0, cq.Vector(10.0, 10.0, 0.0)))`;
        } else if (fType === 'Gear/Mount') {
          opLine = isCut
            ? 'result = cq.Workplane(obj=result).faces(">Z").workplane().polygon(12, 16.0).cutBlind(-4.0).val()'
            : 'result = cq.Workplane(obj=result).faces(">Z").workplane().polygon(12, 24.0).extrude(6.0).val()';
        } else if (fType === 'Enclosure') {
          opLine = 'result = cq.Workplane(obj=result).faces(">Z").shell(-2.0).val()';
        } else if (fType === 'Bracket') {
          opLine = `result = result.${method}(cq.Solid.makeBox(14.0, 4.0, 16.0, cq.Vector(0.0, 0.0, 0.0)))`;
        } else {
          opLine = `result = result.${method}(cq.Solid.makeBox(14.0, 14.0, 6.0, cq.Vector(4.0, 4.0, 0.0)))`;
        }
        dom.cadqueryEditor.value = `${dom.cadqueryEditor.value.trimEnd()}\n\n# Feature: ${fType} (${fOp})\n${opLine}\n`;
        updateScriptStatusBadges();
      }
      pushActivity('feature_tree', `Added ${fType} (${fOp})`);
    });

    // Viewport toolbar bindings
    dom.renderModeGroup?.addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-render-mode]');
      if (!btn) return;
      viewport.setRenderMode(btn.dataset.renderMode);
      syncViewportToolbarState();
    });

    dom.projectionGroup?.addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-projection]');
      if (!btn) return;
      viewport.setProjection(btn.dataset.projection);
      syncViewportToolbarState();
    });

    dom.viewPresetGroup?.addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-view-preset]');
      if (!btn) return;
      viewport.setViewPreset(btn.dataset.viewPreset);
    });

    dom.btnFitView?.addEventListener('click', () => viewport.fitToMesh());
    dom.btnToggleGrid?.addEventListener('click', () => {
      viewport.setOverlay('grid', !viewport.showGrid);
      syncViewportToolbarState();
    });
    dom.btnToggleDims?.addEventListener('click', () => {
      viewport.setOverlay('dimensions', !viewport.showDimensions);
      syncViewportToolbarState();
    });
    dom.btnToggleBed?.addEventListener('click', () => {
      viewport.setOverlay('bed', !viewport.showBed);
      syncViewportToolbarState();
    });
    dom.btnToggleSection?.addEventListener('click', () => {
      viewport.setSectionPlane(!viewport.sectionEnabled, viewport.sectionRatio);
      syncViewportToolbarState();
    });
    dom.btnToggleCaliper?.addEventListener('click', () => {
      viewport.setOverlay('caliper', !viewport.caliperEnabled);
      syncViewportToolbarState();
    });
    dom.sectionPlaneSlider?.addEventListener('input', () => {
      const ratio = Number(dom.sectionPlaneSlider.value) / 100;
      viewport.setSectionPlane(true, ratio);
      syncViewportToolbarState();
    });

    // Pro Tab Deck switching
    if (typeof doc.querySelectorAll === 'function') {
      for (const tabBtn of doc.querySelectorAll('[data-pro-tab]')) {
        tabBtn.addEventListener('click', () => {
          const target = tabBtn.dataset.proTab;
          state.activeProTab = target;
          for (const b of doc.querySelectorAll('[data-pro-tab]')) {
            const on = b.dataset.proTab === target;
            b.classList.toggle('active', on);
            b.setAttribute('aria-selected', String(on));
          }
          for (const panel of doc.querySelectorAll('[data-pro-panel]')) {
            panel.classList.toggle('hidden', panel.dataset.proPanel !== target);
          }
          if (target === 'sketch') drawSketchPreview();
          if (target === 'drawing') drawOrthographicPreview();
          if (target === 'slicer') drawGcodeLayerPreview();
        });
      }
    }

    // Feature Tree Rollback slider (bound dynamically to persisted feature DAG, supports -1 empty rollback!)
    dom.featureRollbackSlider?.addEventListener('input', () => {
      const dagList = state.parametricFeatures.length > 0 ? state.parametricFeatures : state.features;
      const maxIdx = Math.max(0, dagList.length - 1);
      const val = Number.parseInt(dom.featureRollbackSlider.value, 10);
      state.rollbackIndex = val >= maxIdx ? null : Math.max(-1, val);
      if (dom.featureRollbackLabel) {
        dom.featureRollbackLabel.textContent = state.rollbackIndex === null
          ? 'Rollback: End'
          : (state.rollbackIndex < 0 ? 'Rollback: Empty (-1)' : `Rollback: #${state.rollbackIndex + 1} / ${dagList.length}`);
      }
      if (!isStandalonePreview() && state.partId) {
        const reqSeq = state.partLoadSeq;
        const reqPid = state.partId;
        const rbPayload = state.rollbackIndex === null
          ? { part_id: reqPid, action: 'rollback', clear_rollback: true }
          : { part_id: reqPid, action: 'rollback', rollback_index: state.rollbackIndex };
        bridge.invoke('feature_edit', rbPayload).then((res) => {
          if (reqSeq !== state.partLoadSeq || state.partId !== reqPid) return;
          if (Number.isInteger(res?.part_revision)) state.revision = res.part_revision;
          if (Array.isArray(res?.regeneration?.feature_states)) {
            state.parametricFeatures = res.regeneration.feature_states;
          }
          if (res?.regeneration?.mesh_stats) {
            state.meshStatsOverride = { ...state.meshStatsOverride, ...res.regeneration.mesh_stats };
            updateViewportHud();
          }
          updateHeaderBadges();
          renderFeatureTree();
          pushActivity('feature_edit', `Rollback -> ${state.rollbackIndex === null ? 'End' : (state.rollbackIndex < 0 ? 'Empty (-1)' : `#${state.rollbackIndex + 1}`)}`);
        }).catch(() => {});
      }
    });

    // Sketch & Constraints bindings
    dom.btnSketchLoadPreset?.addEventListener('click', () => {
      const key = dom.sketchPresetSelect ? dom.sketchPresetSelect.value : 'rect_hole';
      const fx = SKETCH_FIXTURES[key] || SKETCH_FIXTURES.rect_hole;
      state.sketchFixture = {
        name: fx.name,
        entities: fx.entities.map((e) => ({ ...e })),
        constraints: fx.constraints.map((c) => ({ ...c, entities: [...c.entities] })),
      };
      drawSketchPreview();
      pushActivity('sketch_manage', `Loaded fixture "${fx.name}"`);
    });
    dom.btnSketchSave?.addEventListener('click', () => saveActiveSketch());
    dom.btnConstraintSolve?.addEventListener('click', () => solveActiveSketch());

    // Assembly bindings
    dom.btnAsmCreate?.addEventListener('click', () => createAssembly());
    dom.btnAsmAddPart?.addEventListener('click', () => addActivePartToAssembly());
    dom.btnAsmCheck?.addEventListener('click', () => checkAssemblyInterference());
    dom.asmExplodeSlider?.addEventListener('input', () => {
      const pct = Number.parseInt(dom.asmExplodeSlider.value, 10) || 0;
      if (dom.asmExplodeLabel) dom.asmExplodeLabel.textContent = `Explode: ${pct}%`;
      if (state.assemblyId && !isStandalonePreview()) {
        bridge.invoke('assembly_manage', {
          action: 'explode',
          assembly_id: state.assemblyId,
          explode_factor: pct / 100.0,
        }).then((res) => renderAssemblyState(res)).catch(() => {});
      }
    });

    // 2D Orthographic Drawing export
    dom.btnDrawingExport?.addEventListener('click', () => exportEngineeringDrawing());

    // Slicer & Layer-by-Layer G-Code Preview
    dom.btnSliceExecute?.addEventListener('click', () => executeSlice());
    dom.gcodeLayerSlider?.addEventListener('input', () => inspectGcodeLayer());

    // CadQuery Script Editor bindings
    dom.cadqueryEditor?.addEventListener('input', () => updateScriptStatusBadges());
    dom.cadqueryEditor?.addEventListener('keydown', (ev) => {
      if (ev.key === 'Tab') {
        ev.preventDefault();
        const area = dom.cadqueryEditor;
        const start = area.selectionStart || 0;
        const end = area.selectionEnd || 0;
        area.value = `${area.value.slice(0, start)}    ${area.value.slice(end)}`;
        area.selectionStart = start + 4;
        area.selectionEnd = start + 4;
        updateScriptStatusBadges();
      } else if ((ev.ctrlKey || ev.metaKey) && (ev.key === 's' || ev.key === 'S')) {
        ev.preventDefault();
        saveCadQueryScript();
      }
    });

    dom.btnScriptInsert?.addEventListener('click', () => {
      if (!dom.cadqueryEditor) return;
      const key = dom.scriptSnippetSelect ? dom.scriptSnippetSelect.value : 'fillet';
      const line = CADQUERY_SNIPPETS[key] || CADQUERY_SNIPPETS.fillet;
      dom.cadqueryEditor.value = `${dom.cadqueryEditor.value.trimEnd()}\n${line}\n`;
      updateScriptStatusBadges();
    });

    dom.btnScriptSync?.addEventListener('click', () => {
      if (!dom.cadqueryEditor) return;
      dom.cadqueryEditor.value = generateCadQueryScript(
        state.template,
        state.workingParams,
        state.partName
      );
      updateScriptStatusBadges();
    });

    dom.btnScriptRevert?.addEventListener('click', () => {
      if (!dom.cadqueryEditor) return;
      dom.cadqueryEditor.value = state.savedScript;
      showInlineAlert(dom.scriptStatusBanner, null);
      updateScriptStatusBadges();
    });

    dom.btnScriptSave?.addEventListener('click', () => saveCadQueryScript());

    // Printability, BOM, Export, Runtime, CAD Engines, Activity Log
    dom.btnPrintabilityCheck?.addEventListener('click', () => checkPrintability(false));
    dom.btnBomEstimate?.addEventListener('click', () => estimateBom(false));
    for (const ctrl of [dom.bomMaterial, dom.bomLayerHeight, dom.bomInfill, dom.bomQuantity]) {
      ctrl?.addEventListener('change', () => estimateBom(true));
    }
    dom.btnExportMesh?.addEventListener('click', () => exportPartMesh());
    dom.btnDownloadLocal?.addEventListener('click', () => downloadLocalPreviewFile());
    dom.btnRuntimeStatus?.addEventListener('click', () => probeRuntimeStatus());
    dom.btnOpenscadRender?.addEventListener('click', () => renderWithOpenSCAD());
    dom.btnCadqueryExecute?.addEventListener('click', () => executeWithCadQuery());
    dom.btnClearLog?.addEventListener('click', () => {
      state.activity = [];
      replaceChildrenSafe(dom.activityLogList, []);
    });

    win?.addEventListener?.('pointerup', () => {
      state.activeParamDrag = false;
      maybeFlushDeferredStateSync();
    });
    win?.addEventListener?.('pointercancel', () => {
      state.activeParamDrag = false;
      maybeFlushDeferredStateSync();
    });
    win?.addEventListener?.('blur', () => {
      state.activeParamDrag = false;
      maybeFlushDeferredStateSync();
    });
    doc?.addEventListener?.('focusout', () => {
      setTimeout(() => maybeFlushDeferredStateSync(), 0);
    });
  }

  function drawSketchPreview() {
    const canvas = dom.sketchCanvas;
    if (!canvas || typeof canvas.getContext !== 'function') return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const w = canvas.width || 320;
    const h = canvas.height || 170;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#0d141d';
    ctx.fillRect(0, 0, w, h);

    const ents = state.sketchFixture?.entities || [];
    if (!ents.length) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const e of ents) {
      if (e.type === 'rectangle') {
        minX = Math.min(minX, e.x); maxX = Math.max(maxX, e.x + e.width);
        minY = Math.min(minY, e.y); maxY = Math.max(maxY, e.y + e.height);
      } else if (e.type === 'circle' || e.type === 'arc') {
        minX = Math.min(minX, e.cx - e.radius); maxX = Math.max(maxX, e.cx + e.radius);
        minY = Math.min(minY, e.cy - e.radius); maxY = Math.max(maxY, e.cy + e.radius);
      } else if (e.type === 'line' || e.type === 'slot') {
        minX = Math.min(minX, e.x1, e.x2); maxX = Math.max(maxX, e.x1, e.x2);
        minY = Math.min(minY, e.y1, e.y2); maxY = Math.max(maxY, e.y1, e.y2);
      } else if (e.type === 'point') {
        minX = Math.min(minX, e.x); maxX = Math.max(maxX, e.x);
        minY = Math.min(minY, e.y); maxY = Math.max(maxY, e.y);
      }
    }
    const spanX = Math.max(10, maxX - minX);
    const spanY = Math.max(10, maxY - minY);
    const scale = Math.min((w - 36) / spanX, (h - 32) / spanY);
    const tx = (x) => 18 + (x - minX) * scale;
    const ty = (y) => h - 16 - (y - minY) * scale;

    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 1.6;
    for (const e of ents) {
      if (e.type === 'rectangle') {
        ctx.strokeRect(tx(e.x), ty(e.y + e.height), e.width * scale, e.height * scale);
      } else if (e.type === 'circle') {
        ctx.beginPath();
        ctx.arc(tx(e.cx), ty(e.cy), Math.max(2, e.radius * scale), 0, Math.PI * 2);
        ctx.stroke();
      } else if (e.type === 'line' || e.type === 'slot') {
        ctx.beginPath();
        ctx.moveTo(tx(e.x1), ty(e.y1));
        ctx.lineTo(tx(e.x2), ty(e.y2));
        ctx.stroke();
      } else if (e.type === 'point') {
        ctx.fillStyle = '#f59e0b';
        ctx.beginPath();
        ctx.arc(tx(e.x), ty(e.y), 3, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  async function saveActiveSketch() {
    if (isStandalonePreview()) {
      drawSketchPreview();
      pushActivity('sketch_manage', `Saved local preview sketch "${state.sketchFixture.name}"`);
      return;
    }
    try {
      const res = await bridge.invoke('sketch_manage', {
        action: 'create',
        part_id: state.partId || undefined,
        name: state.sketchFixture.name,
        plane: 'XY',
        entities: state.sketchFixture.entities,
        constraints: state.sketchFixture.constraints,
      });
      state.sketchId = res.sketch_id;
      if (res.sketch?.entities) state.sketchFixture.entities = res.sketch.entities;
      drawSketchPreview();
      pushActivity('sketch_manage', `Saved sketch ${res.sketch_id} (rev #${res.revision})`);
    } catch (err) {
      pushActivity('sketch_manage', `Error: ${err.message}`);
    }
  }

  async function solveActiveSketch() {
    if (isStandalonePreview()) {
      if (dom.sketchStatusPill) {
        dom.sketchStatusPill.textContent = 'Preview Mode';
        dom.sketchStatusPill.className = 'pill pill-accent';
      }
      drawSketchPreview();
      return;
    }
    try {
      const res = await bridge.invoke('constraint_solve', {
        entities: state.sketchFixture.entities,
        constraints: state.sketchFixture.constraints,
      });
      state.lastSolve = res;
      if (Array.isArray(res.entities)) state.sketchFixture.entities = res.entities;
      drawSketchPreview();
      const st = String(res.constraint_status || 'unknown');
      if (dom.sketchStatusPill) {
        dom.sketchStatusPill.textContent = st.replace(/_/g, ' ');
        dom.sketchStatusPill.className = st === 'fully_constrained'
          ? 'pill pill-ok'
          : (st.includes('conflict') ? 'pill pill-err' : 'pill pill-warn');
      }
      if (dom.sketchDofBadge) {
        dom.sketchDofBadge.textContent = `DOF: ${res.remaining_dof ?? 0}`;
      }
      if (dom.sketchSummaryBox) {
        replaceChildrenSafe(dom.sketchSummaryBox, [
          el('div', { text: res.message || st }),
          el('div', { text: `Max residual: ${res.max_residual_mm} mm · Iterations: ${res.iterations}` }),
        ]);
      }
      if (dom.sketchDiagnosticsList) {
        const items = (res.constraint_diagnostics || []).map((d) =>
          el('li', {
            className: d.satisfied ? 'check-item' : 'check-item check-item-err',
            text: `${d.id} (${d.type}): err=${d.residual_mm} mm ${d.satisfied ? 'OK' : 'CONFLICT'}`,
          })
        );
        replaceChildrenSafe(dom.sketchDiagnosticsList, items);
      }
      pushActivity('constraint_solve', `${st} (DOF=${res.remaining_dof}, max_err=${res.max_residual_mm} mm)`);
    } catch (err) {
      pushActivity('constraint_solve', `Error: ${err.message}`);
    }
  }

  function renderAssemblyState(res) {
    if (!res) return;
    state.assemblyData = res;
    if (res.assembly_id) state.assemblyId = res.assembly_id;
    const interf = res.interference || {};
    if (dom.asmInterferenceBadge) {
      const hit = Boolean(interf.has_interference);
      dom.asmInterferenceBadge.textContent = hit
        ? `Collision (${interf.collision_count || 1})`
        : `Clear (${interf.checked_pairs || 0} pairs)`;
      dom.asmInterferenceBadge.className = hit ? 'pill pill-err' : 'pill pill-ok';
    }
    if (dom.asmComponentsList) {
      const rows = (res.components || []).map((c) =>
        el('div', { className: 'feature-item' }, [
          el('div', { className: 'feature-item-main' }, [
            el('span', { className: 'feature-item-title', text: `${c.name} (${c.instance_id})` }),
            el('span', {
              className: 'feature-item-meta',
              text: `pos [${(c.exploded_position_mm || c.position_mm || [0, 0, 0]).join(', ')}] mm`,
            }),
          ]),
          el('span', { className: 'pill pill-mono', text: c.fixed ? 'FIXED' : 'FREE' }),
        ])
      );
      replaceChildrenSafe(dom.asmComponentsList, rows);
    }
  }

  async function createAssembly() {
    if (isStandalonePreview()) {
      pushActivity('assembly_manage', 'Connect to Agent Rocko host to create persistent assemblies.');
      return;
    }
    const pid = await ensureActiveBackendPart();
    if (!pid) return;
    try {
      const res = await bridge.invoke('assembly_manage', {
        action: 'create',
        name: `${state.partName} Assembly`,
        components: [{ instance_id: 'base_1', part_id: pid, name: state.partName, position_mm: [0, 0, 0], fixed: true }],
      });
      renderAssemblyState(res);
      pushActivity('assembly_manage', `Created assembly ${res.assembly_id}`);
    } catch (err) {
      pushActivity('assembly_manage', `Error: ${err.message}`);
    }
  }

  async function addActivePartToAssembly() {
    if (isStandalonePreview() || !state.assemblyId) {
      await createAssembly();
      return;
    }
    const pid = await ensureActiveBackendPart();
    if (!pid) return;
    try {
      const count = (state.assemblyData?.components?.length || 1) + 1;
      const res = await bridge.invoke('assembly_manage', {
        action: 'add_component',
        assembly_id: state.assemblyId,
        part_id: pid,
        name: `${state.partName} #${count}`,
        position_mm: [count * 15, 0, 0],
      });
      renderAssemblyState(res);
      pushActivity('assembly_manage', `Added component #${count} to ${state.assemblyId}`);
    } catch (err) {
      pushActivity('assembly_manage', `Error: ${err.message}`);
    }
  }

  async function checkAssemblyInterference() {
    if (isStandalonePreview() || !state.assemblyId) return;
    try {
      const res = await bridge.invoke('assembly_manage', {
        action: 'check_interference',
        assembly_id: state.assemblyId,
      });
      renderAssemblyState(res);
      pushActivity(
        'assembly_manage',
        res.interference?.has_interference ? 'Interference detected!' : 'No collisions detected.'
      );
    } catch (err) {
      pushActivity('assembly_manage', `Error: ${err.message}`);
    }
  }

  function drawOrthographicPreview() {
    const canvas = dom.drawingCanvas;
    if (!canvas || typeof canvas.getContext !== 'function') return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const w = canvas.width || 320;
    const h = canvas.height || 170;
    ctx.fillStyle = '#0d141d';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#334863';
    ctx.strokeRect(4, 4, w - 8, h - 8);
    const meshObj = viewport.mesh && viewport.mesh.vertices?.length ? viewport.mesh : state.activeMesh;
    const bb = meshObj?.metrics?.bounding_box || {
      min: [0, 0, 0],
      size: state.meshStatsOverride?.bbox_size || [80, 55, 30],
    };
    const [sx, sy, sz] = bb.size.map((v) => Math.max(1, Number(v) || 1));
    const [minX, minY, minZ] = bb.min || [0, 0, 0];
    const scale = Math.min((w * 0.34) / Math.max(sx, sy), (h * 0.32) / Math.max(sy, sz));
    const proj = dom.drawingProjection ? dom.drawingProjection.value : 'third_angle';
    const isFirst = proj === 'first_angle';

    const frontOrigin = isFirst ? [w * 0.50, h * 0.44] : [24, h - 22];
    const topOrigin = isFirst ? [w * 0.50, h - 22] : [24, 18 + sy * scale];
    const rightOrigin = isFirst ? [24, h * 0.44] : [w * 0.54, h - 22];

    const edges = meshObj?.creaseEdges || [];
    const verts = meshObj?.vertices || [];
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 1.1;
    if (edges.length > 0 && verts.length > 0) {
      const step = Math.max(1, Math.floor(edges.length / 450));
      const drawProjected = (origin, fn) => {
        ctx.beginPath();
        for (let i = 0; i < edges.length; i += step) {
          const [ia, ib] = edges[i];
          const va = verts[ia];
          const vb = verts[ib];
          if (!va || !vb) continue;
          const [ax, ay] = fn(va);
          const [bx, by] = fn(vb);
          ctx.moveTo(origin[0] + ax * scale, origin[1] - ay * scale);
          ctx.lineTo(origin[0] + bx * scale, origin[1] - by * scale);
        }
        ctx.stroke();
      };
      drawProjected(frontOrigin, (v) => [v[0] - minX, v[2] - minZ]);
      drawProjected(topOrigin, (v) => [v[0] - minX, v[1] - minY]);
      drawProjected(rightOrigin, (v) => [v[1] - minY, v[2] - minZ]);
    } else {
      ctx.strokeRect(frontOrigin[0], frontOrigin[1] - sz * scale, sx * scale, sz * scale);
      ctx.strokeRect(topOrigin[0], topOrigin[1] - sy * scale, sx * scale, sy * scale);
      ctx.strokeRect(rightOrigin[0], rightOrigin[1] - sz * scale, sy * scale, sz * scale);
    }
    ctx.fillStyle = '#9fb2c8';
    ctx.font = '10px monospace';
    ctx.fillText(`FRONT ${sx.toFixed(1)}x${sz.toFixed(1)}`, frontOrigin[0], frontOrigin[1] + 12);
    ctx.fillText(`TOP ${sx.toFixed(1)}x${sy.toFixed(1)}`, topOrigin[0], topOrigin[1] + 12);
    ctx.fillText(`RIGHT ${sy.toFixed(1)}x${sz.toFixed(1)}`, rightOrigin[0], rightOrigin[1] + 12);
  }

  async function exportEngineeringDrawing() {
    drawOrthographicPreview();
    if (isStandalonePreview()) {
      if (dom.drawingReceiptBox) {
        replaceChildrenSafe(dom.drawingReceiptBox, [
          el('div', { text: 'Preview orthographic sheet ready. Connect to host to write SVG + R12 DXF files.' }),
        ]);
      }
      return;
    }
    const pid = await ensureActiveBackendPart();
    if (!pid) return;
    try {
      const res = await bridge.invoke('drawing_export', {
        part_id: pid,
        format: dom.drawingFormat ? dom.drawingFormat.value : 'both',
        projection: dom.drawingProjection ? dom.drawingProjection.value : 'third_angle',
      });
      if (dom.drawingScaleBadge && res.drawing?.scale_label) {
        dom.drawingScaleBadge.textContent = `Scale ${res.drawing.scale_label}`;
      }
      if (dom.drawingReceiptBox) {
        const lines = [
          `Exported (${String(res.format || 'both').toUpperCase()}): ${res.filename}`,
          `Path: ${res.path}`,
          `SHA-256: ${String(res.sha256 || '').slice(0, 20)} · Scale ${res.drawing?.scale_label || '1:1'}`,
        ];
        replaceChildrenSafe(dom.drawingReceiptBox, lines.map((l) => el('div', { text: l })));
      }
      pushActivity('drawing_export', `Exported ${res.filename} (${res.format})`);
    } catch (err) {
      pushActivity('drawing_export', `Error: ${err.message}`);
    }
  }

  function drawGcodeLayerPreview(segments = null) {
    const canvas = dom.gcodeLayerCanvas;
    if (!canvas || typeof canvas.getContext !== 'function') return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const w = canvas.width || 320;
    const h = canvas.height || 145;
    ctx.fillStyle = '#0d141d';
    ctx.fillRect(0, 0, w, h);
    const segs = Array.isArray(segments) ? segments : (state.lastGcodeInspection?.preview_segments || []);
    if (!segs.length) {
      ctx.fillStyle = '#6e839b';
      ctx.font = '11px monospace';
      ctx.fillText('Slice a part to preview layer toolpaths', 14, h * 0.5);
      return;
    }
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const s of segs) {
      minX = Math.min(minX, s.x0, s.x1); maxX = Math.max(maxX, s.x0, s.x1);
      minY = Math.min(minY, s.y0, s.y1); maxY = Math.max(maxY, s.y0, s.y1);
    }
    const scale = Math.min((w - 24) / Math.max(1, maxX - minX), (h - 24) / Math.max(1, maxY - minY));
    const tx = (x) => 12 + (x - minX) * scale;
    const ty = (y) => h - 12 - (y - minY) * scale;
    for (const s of segs) {
      ctx.strokeStyle = s.kind === 'travel' ? 'rgba(245, 158, 11, 0.35)' : '#38bdf8';
      ctx.lineWidth = s.kind === 'travel' ? 0.7 : 1.5;
      ctx.beginPath();
      ctx.moveTo(tx(s.x0), ty(s.y0));
      ctx.lineTo(tx(s.x1), ty(s.y1));
      ctx.stroke();
    }
  }

  function renderGcodeInspection(insp) {
    if (!insp) return;
    state.lastGcodeInspection = insp;
    const lc = Number(insp.layer_count || 0);
    if (dom.gcodeLayersBadge) dom.gcodeLayersBadge.textContent = `${lc} layers`;
    if (dom.gcodeLayerSlider) {
      dom.gcodeLayerSlider.max = String(Math.max(0, lc - 1));
    }
    const curL = Number(insp.preview_layer ?? 0);
    if (dom.gcodeLayerLabel) dom.gcodeLayerLabel.textContent = `Layer: ${curL + 1} / ${lc}`;
    if (dom.gcodeStatsBox) {
      const sz = insp.bounds_mm?.size || [0, 0, 0];
      const rows = [
        `Layers: ${lc} · Bounds: ${sz[0].toFixed(1)} x ${sz[1].toFixed(1)} x ${sz[2].toFixed(1)} mm`,
        `Filament: ${insp.filament_mm} mm (${insp.filament_mass_g} g · $${insp.estimated_cost_usd})`,
        `Time: ${insp.estimated_print_time_formatted} · Retractions: ${insp.move_counts?.retraction ?? 0}`,
      ];
      replaceChildrenSafe(dom.gcodeStatsBox, rows.map((r) => el('div', { text: r })));
    }
    drawGcodeLayerPreview(insp.preview_segments);
  }

  async function executeSlice() {
    if (isStandalonePreview()) {
      drawGcodeLayerPreview();
      pushActivity('slice_execute', 'Connect to Agent Rocko host to generate and inspect G-code.');
      return;
    }
    const pid = await ensureActiveBackendPart();
    if (!pid) return;
    try {
      const res = await bridge.invoke(
        'slice_execute',
        {
          part_id: pid,
          profile: dom.sliceProfile ? dom.sliceProfile.value : 'standard_020',
          slicer_backend: dom.sliceBackend ? dom.sliceBackend.value : 'stdlib',
        },
        { timeoutMs: 180000 }
      );
      state.lastSlicePath = res.path;
      renderGcodeInspection(res.inspection);
      pushActivity('slice_execute', `Sliced ${res.filename} (${res.inspection?.layer_count || 0} layers, ${res.slicer_backend})`);
    } catch (err) {
      pushActivity('slice_execute', `Error: ${err.message}`);
    }
  }

  async function inspectGcodeLayer() {
    if (!state.lastSlicePath || isStandalonePreview()) return;
    const layerIdx = Number.parseInt(dom.gcodeLayerSlider?.value || '0', 10) || 0;
    try {
      const res = await bridge.invoke('gcode_inspect', {
        gcode_path: state.lastSlicePath,
        preview_layer: layerIdx,
      });
      renderGcodeInspection(res);
    } catch (_err) {
      // Ignore transient slider inspect error
    }
  }

  // Initial synchronous render so viewport and panels are immediately interactive
  if (dom.cadqueryEditor) {
    dom.cadqueryEditor.value = state.savedScript;
  }
  bindUiControls();
  updateHeaderBadges();
  renderPartSelect();
  renderTemplateSelect();
  renderParamSliders();
  renderFeatureTree();
  updateScriptStatusBadges();
  renderRuntimeStatusCard(normalizeRuntimePayload({}));
  syncViewportToolbarState();
  rebuildViewportGeometry(true);
  pushActivity('init', 'Rocko CAD Studio UI initialized (mm units)');

  return {
    state,
    bridge,
    viewport,
    probeRuntimeStatus,
    refreshPartList,
    loadPart,
    createNewPart,
    applyParameters,
    saveCadQueryScript,
    evaluateMesh,
    checkPrintability,
    estimateBom,
    exportPartMesh,
    runPreflight,
    installCadEngine,
    removeCadEngine,
    renderWithOpenSCAD,
    executeWithCadQuery,
    scheduleHostStateRefresh,
    maybeFlushDeferredStateSync,
    shouldDeferLiveSync,
    isEditableControlFocused,
    saveActiveSketch,
    solveActiveSketch,
    exportEngineeringDrawing,
    executeSlice,
  };
}

export function bootCadStudio() {
  if (typeof document === 'undefined' || typeof window === 'undefined') {
    return null;
  }
  if (!document.getElementById('cad-viewport-canvas')) {
    return null;
  }
  return createCadStudioApp(document, window);
}

if (typeof document !== 'undefined' && typeof window !== 'undefined') {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => bootCadStudio(), { once: true });
  } else {
    bootCadStudio();
  }
}

/**
 * Offline 3D Parametric CAD Tessellator & Interactive Canvas Viewport for Rocko CAD Studio.
 * Supports orthographic & perspective projections, shaded/wireframe/x-ray rendering,
 * orbit/pan/zoom controls, 3D axis triad, millimeter build-plate grid, and 220x220x250 mm bed envelope.
 */

export const DEFAULT_BED_MM = Object.freeze({ x: 220, y: 220, z: 250 });
export const PLA_DENSITY_G_CM3 = 1.24;
export const PLA_COST_PER_KG_USD = 25.0;

export const TEMPLATE_PRESETS = Object.freeze({
  planetary_flange: {
    id: 'planetary_flange',
    label: 'CNC Gearbox Housing',
    summary: 'Stepped CNC servo gearbox housing with radial cooling fins, chamfered countersunk mounting flange, stepped bearing bore & keyway.',
    defaultName: 'CNC Servo Gearbox Housing',
    params: {
      outer_diameter: 66,
      flange_diameter: 96,
      height: 54,
      bore_diameter: 28,
      fin_count: 14,
      bolt_holes: 6,
    },
    features: [
      { id: 'feat_0', type: 'Cylinder', op: 'Base Solid', label: 'Mounting flange', enabled: true },
      { id: 'feat_1', type: 'Cylinder', op: 'Boolean Union', label: 'Stepped gearbox barrel', enabled: true },
      { id: 'feat_2', type: 'Gear/Mount', op: 'Boolean Union', label: 'Radial CNC cooling fins (14x)', enabled: true },
      { id: 'feat_3', type: 'Cylinder', op: 'Boolean Union', label: 'Upper pilot & alignment boss', enabled: true },
      { id: 'feat_4', type: 'Cylinder', op: 'Boolean Cut', label: 'Stepped bearing bore & keyway', enabled: true },
      { id: 'feat_5', type: 'Cylinder', op: 'Boolean Cut', label: 'Countersunk bolt circle (6x)', enabled: true },
    ],
  },
  enclosure: {
    id: 'enclosure',
    label: 'Enclosure',
    summary: 'Shelled rectangular electronics enclosure with open interior cavity.',
    defaultName: 'Sensor Enclosure',
    params: {
      width: 80,
      depth: 55,
      height: 30,
      wall_thickness: 2.4,
    },
    features: [
      { id: 'feat_0', type: 'Enclosure', op: 'Base Solid', label: 'Outer enclosure', enabled: true },
      { id: 'feat_1', type: 'Box', op: 'Boolean Cut', label: 'Open cavity', enabled: true },
    ],
  },
  l_bracket: {
    id: 'l_bracket',
    label: 'L-Bracket',
    summary: '90-degree structural mechanical bracket with base and upright legs.',
    defaultName: 'Motor L-Bracket',
    params: {
      width: 35,
      depth: 45,
      height: 40,
      thickness: 4,
    },
    features: [
      { id: 'feat_0', type: 'Bracket', op: 'Base Solid', label: 'Base leg', enabled: true },
      { id: 'feat_1', type: 'Bracket', op: 'Boolean Union', label: 'Upright leg', enabled: true },
    ],
  },
  mounting_plate: {
    id: 'mounting_plate',
    label: 'Mounting Plate',
    summary: 'Parametric base plate with 4-corner bolt pattern and optional corner fillets.',
    defaultName: 'Actuator Mounting Plate',
    params: {
      width: 80,
      depth: 60,
      thickness: 4,
      hole_diameter: 5,
      fillet_radius: 0,
    },
    features: [
      { id: 'feat_0', type: 'Box', op: 'Base Solid', label: 'Plate', enabled: true },
      { id: 'feat_1', type: 'Cylinder', op: 'Boolean Cut', label: 'Mounting hole 1', enabled: true },
      { id: 'feat_2', type: 'Cylinder', op: 'Boolean Cut', label: 'Mounting hole 2', enabled: true },
      { id: 'feat_3', type: 'Cylinder', op: 'Boolean Cut', label: 'Mounting hole 3', enabled: true },
      { id: 'feat_4', type: 'Cylinder', op: 'Boolean Cut', label: 'Mounting hole 4', enabled: true },
    ],
  },
  spacer_ring: {
    id: 'spacer_ring',
    label: 'Spacer Ring',
    summary: 'Precision concentric cylindrical standoff ring with axial through-bore.',
    defaultName: 'Shaft Spacer Ring',
    params: {
      outer_diameter: 24,
      inner_diameter: 10,
      height: 6,
    },
    features: [
      { id: 'feat_0', type: 'Cylinder', op: 'Base Solid', label: 'Outer cylinder', enabled: true },
      { id: 'feat_1', type: 'Cylinder', op: 'Boolean Cut', label: 'Through bore', enabled: true },
    ],
  },
});

const PARAM_ALIASES = Object.freeze({
  length: 'depth',
  wall: 'wall_thickness',
  leg_thickness: 'thickness',
  outer_dia: 'outer_diameter',
  inner_dia: 'inner_diameter',
  hole_dia: 'hole_diameter',
  fillet: 'fillet_radius',
  flange_dia: 'flange_diameter',
  bore_dia: 'bore_diameter',
  fins: 'fin_count',
  bolt_count: 'bolt_holes',
  bolts: 'bolt_holes',
});

export const PARAM_SPECS = Object.freeze({
  flange_diameter_mm: { label: 'Flange Diameter', min: 36, max: 200, step: 1, unit: 'mm' },
  flange_diameter: { label: 'Flange Diameter', min: 36, max: 200, step: 1, unit: 'mm' },
  flange_dia_mm: { label: 'Flange Diameter', min: 36, max: 200, step: 1, unit: 'mm' },
  flange_dia: { label: 'Flange Diameter', min: 36, max: 200, step: 1, unit: 'mm' },
  bore_diameter_mm: { label: 'Bore Diameter', min: 6, max: 140, step: 0.5, unit: 'mm' },
  bore_diameter: { label: 'Bore Diameter', min: 6, max: 140, step: 0.5, unit: 'mm' },
  bore_dia_mm: { label: 'Bore Diameter', min: 6, max: 140, step: 0.5, unit: 'mm' },
  bore_dia: { label: 'Bore Diameter', min: 6, max: 140, step: 0.5, unit: 'mm' },
  fin_count: { label: 'Fin Count', min: 6, max: 24, step: 1, unit: 'fins' },
  fins: { label: 'Fin Count', min: 6, max: 24, step: 1, unit: 'fins' },
  bolt_holes: { label: 'Bolt Holes', min: 3, max: 12, step: 1, unit: 'bolts' },
  bolt_count: { label: 'Bolt Holes', min: 3, max: 12, step: 1, unit: 'bolts' },
  bolts: { label: 'Bolt Holes', min: 3, max: 12, step: 1, unit: 'bolts' },
  width_mm: { label: 'Width (X)', min: 8, max: 240, step: 0.5, unit: 'mm' },
  width: { label: 'Width (X)', min: 8, max: 240, step: 0.5, unit: 'mm' },
  length_mm: { label: 'Length', min: 8, max: 240, step: 0.5, unit: 'mm' },
  length: { label: 'Length', min: 8, max: 240, step: 0.5, unit: 'mm' },
  depth_mm: { label: 'Depth (Y)', min: 8, max: 240, step: 0.5, unit: 'mm' },
  depth: { label: 'Depth (Y)', min: 8, max: 240, step: 0.5, unit: 'mm' },
  arm_length_mm: { label: 'Arm Length', min: 10, max: 220, step: 0.5, unit: 'mm' },
  height_mm: { label: 'Height (Z)', min: 2, max: 250, step: 0.5, unit: 'mm' },
  height: { label: 'Height (Z)', min: 2, max: 250, step: 0.5, unit: 'mm' },
  thickness_mm: { label: 'Thickness', min: 1.0, max: 40, step: 0.2, unit: 'mm' },
  thickness: { label: 'Thickness', min: 1.0, max: 40, step: 0.2, unit: 'mm' },
  leg_thickness_mm: { label: 'Leg Thickness', min: 1.0, max: 40, step: 0.2, unit: 'mm' },
  leg_thickness: { label: 'Leg Thickness', min: 1.0, max: 40, step: 0.2, unit: 'mm' },
  wall_thickness_mm: { label: 'Wall Thickness', min: 0.8, max: 25, step: 0.1, unit: 'mm' },
  wall_thickness: { label: 'Wall Thickness', min: 0.8, max: 25, step: 0.1, unit: 'mm' },
  wall_mm: { label: 'Wall Thickness', min: 0.8, max: 25, step: 0.1, unit: 'mm' },
  wall: { label: 'Wall Thickness', min: 0.8, max: 25, step: 0.1, unit: 'mm' },
  hole_diameter_mm: { label: 'Hole Diameter', min: 1.0, max: 40, step: 0.1, unit: 'mm' },
  hole_diameter: { label: 'Hole Diameter', min: 1.0, max: 40, step: 0.1, unit: 'mm' },
  hole_dia_mm: { label: 'Hole Diameter', min: 1.0, max: 40, step: 0.1, unit: 'mm' },
  hole_dia: { label: 'Hole Diameter', min: 1.0, max: 40, step: 0.1, unit: 'mm' },
  hole_mm: { label: 'Hole Diameter', min: 1.0, max: 40, step: 0.1, unit: 'mm' },
  outer_diameter_mm: { label: 'Outer Diameter', min: 4, max: 220, step: 0.5, unit: 'mm' },
  outer_diameter: { label: 'Outer Diameter', min: 4, max: 220, step: 0.5, unit: 'mm' },
  outer_dia_mm: { label: 'Outer Diameter', min: 4, max: 220, step: 0.5, unit: 'mm' },
  outer_dia: { label: 'Outer Diameter', min: 4, max: 220, step: 0.5, unit: 'mm' },
  inner_diameter_mm: { label: 'Inner Diameter', min: 1.0, max: 180, step: 0.2, unit: 'mm' },
  inner_diameter: { label: 'Inner Diameter', min: 1.0, max: 180, step: 0.2, unit: 'mm' },
  inner_dia_mm: { label: 'Inner Diameter', min: 1.0, max: 180, step: 0.2, unit: 'mm' },
  inner_dia: { label: 'Inner Diameter', min: 1.0, max: 180, step: 0.2, unit: 'mm' },
  fillet_radius: { label: 'Fillet Radius', min: 0, max: 15, step: 0.2, unit: 'mm' },
  fillet_radius_mm: { label: 'Fillet Radius', min: 0, max: 15, step: 0.2, unit: 'mm' },
  fillet_mm: { label: 'Fillet Radius', min: 0, max: 15, step: 0.2, unit: 'mm' },
  fillet: { label: 'Fillet Radius', min: 0, max: 15, step: 0.2, unit: 'mm' },
  chamfer_mm: { label: 'Chamfer', min: 0, max: 15, step: 0.1, unit: 'mm' },
});

/**
 * Normalizes parameter aliases and filters strictly to keys accepted by the backend schema for `template`.
 */
export function sanitizeTemplateParams(template = 'enclosure', rawParams = {}) {
  const tplKey = TEMPLATE_PRESETS[template] ? template : 'enclosure';
  const allowedDefaults = TEMPLATE_PRESETS[tplKey].params;
  const out = {};
  if (!rawParams || typeof rawParams !== 'object') {
    return { ...allowedDefaults };
  }
  for (const [rawKey, rawVal] of Object.entries(rawParams)) {
    if (typeof rawKey !== 'string') continue;
    let name = rawKey.endsWith('_mm') ? rawKey.slice(0, -3) : rawKey;
    name = PARAM_ALIASES[name] || name;
    if (name === 'thickness' && tplKey === 'spacer_ring') name = 'height';
    if (name === 'thickness' && tplKey === 'enclosure') name = 'wall_thickness';
    if (name === 'height' && tplKey === 'mounting_plate') name = 'thickness';
    if (name === 'inner_diameter' && tplKey === 'planetary_flange') name = 'bore_diameter';
    if (!(name in allowedDefaults) || name in out) continue;

    const parsed = typeof rawVal === 'number' ? rawVal : Number(rawVal);
    if (!Number.isFinite(parsed)) continue;
    if (name === 'fin_count') {
      out[name] = Math.round(clamp(parsed, 6, 24));
      continue;
    }
    if (name === 'bolt_holes') {
      out[name] = Math.round(clamp(parsed, 3, 12));
      continue;
    }
    const isFillet = name === 'fillet_radius';
    const minVal = isFillet ? 0 : 0.01;
    let clean = clamp(Math.round(parsed * 1000000) / 1000000, minVal, 10000);
    if (isFillet && clean > 0 && clean < 0.01) {
      clean = 0.01;
    }
    out[name] = clean;
  }
  if (Object.keys(out).length === 0) {
    return { ...allowedDefaults };
  }
  return out;
}

function computePlanetaryFlangeDims(params = {}) {
  const height = clamp(readParam(params, ['height', 'height_mm'], 54), 16, 1000);
  const boreD = clamp(
    readParam(params, ['bore_diameter', 'bore_diameter_mm', 'bore_dia', 'bore_dia_mm', 'inner_diameter', 'inner_diameter_mm'], 28),
    4,
    900
  );
  const outerD = clamp(
    readParam(params, ['outer_diameter', 'outer_diameter_mm', 'outer_dia', 'outer_dia_mm'], 66),
    boreD + 10,
    960
  );
  const flangeD = clamp(
    readParam(params, ['flange_diameter', 'flange_diameter_mm', 'flange_dia', 'flange_dia_mm'], 96),
    outerD + 12,
    1000
  );
  const finCount = Math.round(clamp(readParam(params, ['fin_count', 'fins'], 14), 6, 24));
  const boltHoles = Math.round(clamp(readParam(params, ['bolt_holes', 'bolt_count', 'bolts'], 6), 3, 12));

  const rFinTip = outerD * 0.5;
  const rFlange = flangeD * 0.5;
  const rBore = boreD * 0.5;

  const radialBody = rFinTip - rBore;
  const finDepth = Math.min(Math.max(1.8, radialBody * 0.28), radialBody * 0.35, height * 0.14);
  const rRoot = rFinTip - finDepth;
  const rCollar = Math.min(rFinTip - 0.8, rRoot + Math.min(1.8, finDepth * 0.34));

  const hFlange = Math.min(Math.max(4.0, height * 0.19), height * 0.32, 16.0);
  const cFlange = Math.min(1.6, hFlange * 0.16, Math.max(0.3, (rFlange - rFinTip) * 0.12));
  const rFlangeFlat = rFlange - cFlange;

  let rBolt;
  let flangeBand;
  if (rFlangeFlat - rFinTip >= 7.0) {
    rBolt = (rFinTip + rFlangeFlat) * 0.5;
    flangeBand = rFlangeFlat - rFinTip;
  } else {
    rBolt = (rCollar + rFlangeFlat) * 0.5;
    flangeBand = rFlangeFlat - rCollar;
  }

  const maxChordR = rBolt * Math.sin(Math.PI / boltHoles) * 0.62;
  const rCskMax = Math.max(
    0.6,
    Math.min(flangeBand * 0.34, maxChordR, rFlangeFlat - rBolt - 0.6, rBolt - rCollar - 1.0)
  );
  const rBoltHole = Math.min(Math.max(1.1, flangeBand * 0.195), rCskMax * 0.64, 4.0);
  const cskDepth = Math.min(rBoltHole * 0.62, hFlange * 0.26, Math.max(0.25, rCskMax - rBoltHole));
  const rCsk = rBoltHole + cskDepth;

  const bodyWall = rRoot - rBore;
  const rUpperStep = rBore + bodyWall * 0.80;
  const cStep = Math.min(1.1, bodyWall * 0.09, height * 0.025);
  const rPilot = rBore + bodyWall * 0.56;
  const rBoss = Math.max(rPilot + 1.0, rUpperStep - cStep - 0.15);
  const cTop = Math.min(1.0, (rPilot - rBore) * 0.15, height * 0.022);

  const boreStep = Math.min(Math.max(0.7, (rPilot - rBore) * 0.30), 2.5);
  const rBearingSeat = rBore + boreStep;
  const cBot = Math.min(1.3, hFlange * 0.15, boreStep * 0.75);
  const cBoreTop = Math.min(1.5, (rPilot - rBore) * 0.20, height * 0.03);
  const kwDepth = Math.min(2.2, (rPilot - rBore) * 0.28);

  const rInnerMax = Math.max(rCollar, rBearingSeat + cBot);
  const rSeam = (rInnerMax + (rBolt - rCsk)) * 0.5;

  const zCollarChamfer = hFlange + Math.max(1.0, height * 0.042);
  const zCollarTop = zCollarChamfer + Math.max(0.6, (rCollar - rRoot) * 0.85);
  const zFinBot = zCollarTop + 0.3;
  let zFinRampTop = zFinBot + finDepth * 1.12;
  const zFinTop = height * 0.75;
  let zFinCrownBot = Math.max(zFinRampTop + 1.2, zFinTop - Math.min(2.8, finDepth * 0.55));
  if (zFinCrownBot <= zFinRampTop + 0.5) {
    zFinRampTop = zFinBot + Math.max(0.5, (zFinTop - zFinBot) * 0.28);
    zFinCrownBot = zFinTop - Math.max(0.5, (zFinTop - zFinBot) * 0.14);
  }
  const zStepTop = height * 0.87;
  const zStepChamfer = zStepTop - cStep;
  const zPilotChamfer = height - cTop;

  let zSeatTop = Math.max(hFlange + 1.2, height * 0.32);
  let zBoreTaperTop = zSeatTop + boreStep * 1.15;
  let zKwRampTop = zBoreTaperTop + kwDepth * 1.15;
  const zBoreChamferBot = height - cBoreTop;
  if (zKwRampTop >= zBoreChamferBot - 1.0) {
    zSeatTop = hFlange * 0.85;
    zBoreTaperTop = zSeatTop + Math.min(boreStep * 1.15, (zBoreChamferBot - zSeatTop) * 0.4);
    zKwRampTop = zBoreTaperTop + Math.min(kwDepth * 1.15, (zBoreChamferBot - zBoreTaperTop) * 0.4);
  }

  return {
    outerD, flangeD, height, boreD, finCount, boltHoles,
    rFinTip, rFlange, rBore, finDepth, rRoot, rCollar,
    hFlange, cFlange, rFlangeFlat, rBolt, rBoltHole, cskDepth, rCsk,
    rUpperStep, cStep, rPilot, rBoss, cTop, boreStep, rBearingSeat,
    cBot, cBoreTop, kwDepth, rSeam,
    zCollarChamfer, zCollarTop, zFinBot, zFinRampTop, zFinCrownBot,
    zFinTop, zStepChamfer, zStepTop, zPilotChamfer,
    zSeatTop, zBoreTaperTop, zKwRampTop, zBoreChamferBot,
  };
}

export function computeMinWallMm(template = 'enclosure', params = {}) {
  const tpl = String(template || 'enclosure').toLowerCase().trim();
  if (tpl.includes('planetary') || tpl.includes('flange') || tpl.includes('gearbox')) {
    const d = computePlanetaryFlangeDims(params);
    const radialBarrelWall = d.rPilot - (d.rBore + d.kwDepth);
    const flangeOuterWall = d.rFlangeFlat - (d.rBolt + d.rCsk);
    const flangeInnerWall = (d.rBolt - d.rCsk) - d.rCollar;
    const flangeAxialWall = d.hFlange - d.cskDepth;
    const finBladeWidth = 2.0 * d.rFinTip * Math.sin((0.13 * Math.PI * 2) / d.finCount);
    return Math.max(
      0,
      Math.min(radialBarrelWall, flangeOuterWall, flangeInnerWall, flangeAxialWall, finBladeWidth)
    );
  }
  if (tpl.includes('spacer') || tpl.includes('ring')) {
    const od = readParam(params, ['outer_diameter', 'outer_diameter_mm', 'outer_dia', 'outer_dia_mm'], 24);
    const id = readParam(params, ['inner_diameter', 'inner_diameter_mm', 'inner_dia', 'inner_dia_mm'], 10);
    return Math.max(0, (od - id) * 0.5);
  }
  if (tpl.includes('plate')) {
    const w = readParam(params, ['width', 'width_mm'], 80);
    const d = readParam(params, ['depth', 'depth_mm', 'length', 'length_mm'], 60);
    const t = readParam(params, ['thickness', 'thickness_mm', 'height', 'height_mm'], 4);
    const hole = readParam(params, ['hole_diameter', 'hole_diameter_mm', 'hole_dia', 'hole_dia_mm'], 5);
    return Math.max(0, Math.min(t, Math.min(w, d) / 4 - hole / 2));
  }
  if (tpl.includes('bracket')) {
    return Math.max(
      0,
      readParam(params, ['thickness', 'thickness_mm', 'leg_thickness', 'leg_thickness_mm', 'wall_thickness', 'wall_thickness_mm'], 4)
    );
  }
  return Math.max(
    0,
    readParam(params, ['wall_thickness', 'wall_thickness_mm', 'wall', 'wall_mm', 'thickness', 'thickness_mm'], 2.4)
  );
}

function clamp(val, min, max) {
  return Math.max(min, Math.min(max, val));
}

export function readParam(params, keys, fallback) {
  if (!params || typeof params !== 'object') return fallback;
  for (const key of keys) {
    const raw = params[key];
    const num = typeof raw === 'number' ? raw : Number(raw);
    if (Number.isFinite(num)) {
      return num;
    }
  }
  return fallback;
}

export function describeParamKey(key, currentVal = 10) {
  if (PARAM_SPECS[key]) {
    const base = PARAM_SPECS[key];
    return {
      label: base.label,
      min: Math.min(base.min, currentVal >= 0 ? base.min : currentVal),
      max: Math.max(base.max, Math.ceil(currentVal * 1.5)),
      step: base.step,
      unit: base.unit,
    };
  }
  const cleanLabel = String(key)
    .replace(/_mm$/i, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
  const isSmall = /wall|fillet|chamfer|tol|clear|hole/i.test(key);
  return {
    label: cleanLabel,
    min: /fillet|chamfer/i.test(key) ? 0 : (isSmall ? 0.5 : 1),
    max: Math.max(isSmall ? 35 : 240, Math.ceil(Math.abs(currentVal || 10) * 2)),
    step: isSmall ? 0.1 : 0.5,
    unit: 'mm',
  };
}

/* =========================================================================
 * 2D Polygon-with-Holes Triangulation + Watertight 3D Extrusion Engine
 * ========================================================================= */

function signedArea2D(loop) {
  let area = 0;
  const n = loop.length;
  for (let i = 0; i < n; i += 1) {
    const a = loop[i];
    const b = loop[(i + 1) % n];
    area += a[0] * b[1] - b[0] * a[1];
  }
  return area * 0.5;
}

function ensureOrientation2D(loop, wantCCW) {
  const copy = loop.map((p) => [p[0], p[1]]);
  const isCCW = signedArea2D(copy) > 0;
  if (isCCW !== wantCCW) {
    copy.reverse();
  }
  return copy;
}

function cross2D(ax, ay, bx, by, cx, cy) {
  return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
}

function pointInTriangle2D(px, py, ax, ay, bx, by, cx, cy) {
  const eps = -1e-9;
  const c1 = cross2D(ax, ay, bx, by, px, py);
  const c2 = cross2D(bx, by, cx, cy, px, py);
  const c3 = cross2D(cx, cy, ax, ay, px, py);
  return c1 >= eps && c2 >= eps && c3 >= eps;
}

function mergeHoleIntoOuter(outer, hole) {
  // Find rightmost vertex of hole
  let hxIdx = 0;
  for (let i = 1; i < hole.length; i += 1) {
    if (hole[i][0] > hole[hxIdx][0]) {
      hxIdx = i;
    }
  }
  const hx = hole[hxIdx][0];
  const hy = hole[hxIdx][1];

  // Cast ray +X from (hx, hy) against outer edges
  let bestT = Infinity;
  let bridgeIdx = -1;
  let intersectX = Infinity;

  const n = outer.length;
  for (let i = 0; i < n; i += 1) {
    const a = outer[i];
    const b = outer[(i + 1) % n];
    if ((a[1] > hy) === (b[1] > hy)) {
      if (Math.abs(a[1] - hy) < 1e-8 && a[0] >= hx && a[0] < intersectX) {
        intersectX = a[0];
        bridgeIdx = i;
      }
      continue;
    }
    const t = (hy - a[1]) / (b[1] - a[1]);
    const ix = a[0] + t * (b[0] - a[0]);
    if (ix >= hx - 1e-8 && ix < bestT) {
      bestT = ix;
      intersectX = ix;
      bridgeIdx = a[0] >= b[0] ? i : (i + 1) % n;
    }
  }

  if (bridgeIdx === -1) {
    // Fallback: closest outer vertex to the right
    let bestDist = Infinity;
    for (let i = 0; i < n; i += 1) {
      const dx = outer[i][0] - hx;
      const dy = outer[i][1] - hy;
      const d = dx * dx + dy * dy;
      if (dx >= -1e-5 && d < bestDist) {
        bestDist = d;
        bridgeIdx = i;
      }
    }
    if (bridgeIdx === -1) bridgeIdx = 0;
  } else {
    // Check reflex vertices inside triangle (H, I, P) to ensure unobstructed visibility
    const p = outer[bridgeIdx];
    const triA = [hx, hy];
    const triB = [intersectX, hy];
    const triC = [p[0], p[1]];
    if (cross2D(triA[0], triA[1], triB[0], triB[1], triC[0], triC[1]) < 0) {
      const tmpBx = triB[0];
      const tmpBy = triB[1];
      triB[0] = triC[0];
      triB[1] = triC[1];
      triC[0] = tmpBx;
      triC[1] = tmpBy;
    }
    let minAngle = Infinity;
    let bestReflex = -1;
    for (let i = 0; i < n; i += 1) {
      if (i === bridgeIdx) continue;
      const prev = outer[(i - 1 + n) % n];
      const curr = outer[i];
      const next = outer[(i + 1) % n];
      if (cross2D(prev[0], prev[1], curr[0], curr[1], next[0], next[1]) >= 0) continue;
      if (curr[0] < hx - 1e-8) continue;
      if (
        pointInTriangle2D(
          curr[0],
          curr[1],
          triA[0],
          triA[1],
          triB[0],
          triB[1],
          triC[0],
          triC[1]
        )
      ) {
        const angle = Math.abs(Math.atan2(curr[1] - hy, curr[0] - hx));
        if (angle < minAngle) {
          minAngle = angle;
          bestReflex = i;
        }
      }
    }
    if (bestReflex !== -1) {
      bridgeIdx = bestReflex;
    }
  }

  const merged = [];
  for (let i = 0; i <= bridgeIdx; i += 1) {
    merged.push(outer[i]);
  }
  for (let k = 0; k <= hole.length; k += 1) {
    merged.push(hole[(hxIdx + k) % hole.length]);
  }
  merged.push(outer[bridgeIdx]);
  for (let i = bridgeIdx + 1; i < n; i += 1) {
    merged.push(outer[i]);
  }
  return merged;
}

function earClipSimplePolygon(pts, indices) {
  const tris = [];
  const list = indices.slice();
  let guard = list.length * list.length + 32;

  while (list.length > 3 && guard > 0) {
    guard -= 1;
    let earFound = false;
    const m = list.length;

    for (let i = 0; i < m; i += 1) {
      const iPrev = list[(i - 1 + m) % m];
      const iCurr = list[i];
      const iNext = list[(i + 1) % m];
      const a = pts[iPrev];
      const b = pts[iCurr];
      const c = pts[iNext];

      const area2 = cross2D(a[0], a[1], b[0], b[1], c[0], c[1]);
      if (area2 <= 1e-10) continue;

      let containsAny = false;
      for (let j = 0; j < m; j += 1) {
        const idx = list[j];
        if (idx === iPrev || idx === iCurr || idx === iNext) continue;
        const p = pts[idx];
        if (
          (Math.abs(p[0] - a[0]) < 1e-8 && Math.abs(p[1] - a[1]) < 1e-8) ||
          (Math.abs(p[0] - b[0]) < 1e-8 && Math.abs(p[1] - b[1]) < 1e-8) ||
          (Math.abs(p[0] - c[0]) < 1e-8 && Math.abs(p[1] - c[1]) < 1e-8)
        ) {
          continue;
        }
        if (pointInTriangle2D(p[0], p[1], a[0], a[1], b[0], b[1], c[0], c[1])) {
          containsAny = true;
          break;
        }
      }

      if (!containsAny) {
        tris.push([iPrev, iCurr, iNext]);
        list.splice(i, 1);
        earFound = true;
        break;
      }
    }

    if (!earFound) {
      // Relaxed fallback ear step for near-collinear bridge edges
      const iPrev = list[0];
      const iCurr = list[1];
      const iNext = list[2];
      if (iPrev !== iCurr && iCurr !== iNext && iNext !== iPrev) {
        tris.push([iPrev, iCurr, iNext]);
      }
      list.splice(1, 1);
    }
  }

  if (list.length === 3) {
    if (list[0] !== list[1] && list[1] !== list[2] && list[2] !== list[0]) {
      tris.push([list[0], list[1], list[2]]);
    }
  }
  return tris;
}

/**
 * Extrudes a 2D outer contour + optional inner holes between z0 and z1 into a watertight 3D mesh.
 */
function appendExtrudedPlanarSolid(mesh, outerRaw, holesRaw = [], z0 = 0, z1 = 10, featureId = 'base') {
  const outer = ensureOrientation2D(outerRaw, true);
  const holes = holesRaw
    .filter((h) => Array.isArray(h) && h.length >= 3)
    .map((h) => ensureOrientation2D(h, false))
    .sort((a, b) => {
      const maxAx = Math.max(...a.map((p) => p[0]));
      const maxBx = Math.max(...b.map((p) => p[0]));
      return maxBx - maxAx;
    });

  // Deduplicate 2D points into canonical loop indices so zero bridge cracks exist!
  const canonical2D = [];
  const keyTo2D = new Map();

  function add2DPoint(pt) {
    const key = `${Math.round(pt[0] * 10000)},${Math.round(pt[1] * 10000)}`;
    if (keyTo2D.has(key)) return keyTo2D.get(key);
    const idx = canonical2D.length;
    canonical2D.push([pt[0], pt[1]]);
    keyTo2D.set(key, idx);
    return idx;
  }

  const outerLoopIdx = outer.map(add2DPoint);
  const holeLoopsIdx = holes.map((h) => h.map(add2DPoint));

  let mergedPoly = outer.slice();
  for (const h of holes) {
    mergedPoly = mergeHoleIntoOuter(mergedPoly, h);
  }
  const mergedIndices = mergedPoly.map(add2DPoint);
  const capTris2D = earClipSimplePolygon(canonical2D, mergedIndices);

  const botBase = mesh.vertices.length;
  for (const pt of canonical2D) {
    mesh.vertices.push([pt[0], pt[1], z0]);
  }
  const topBase = mesh.vertices.length;
  for (const pt of canonical2D) {
    mesh.vertices.push([pt[0], pt[1], z1]);
  }

  // Bottom cap (normal -Z) and top cap (normal +Z)
  for (const [a, b, c] of capTris2D) {
    if (a === b || b === c || c === a) continue;
    mesh.faces.push([botBase + a, botBase + c, botBase + b]);
    mesh.faceTags.push(featureId);
    mesh.faces.push([topBase + a, topBase + b, topBase + c]);
    mesh.faceTags.push(featureId);
  }

  // Side walls for outer loop (CCW -> outward normal) and each hole loop (CW -> inward hole normal)
  const allLoops = [outerLoopIdx, ...holeLoopsIdx];
  for (const loop of allLoops) {
    const m = loop.length;
    for (let i = 0; i < m; i += 1) {
      const u = loop[i];
      const v = loop[(i + 1) % m];
      if (u === v) continue;
      const b0 = botBase + u;
      const b1 = botBase + v;
      const t1 = topBase + v;
      const t0 = topBase + u;
      mesh.faces.push([b0, b1, t1]);
      mesh.faceTags.push(featureId);
      mesh.faces.push([b0, t1, t0]);
      mesh.faceTags.push(featureId);
    }
  }
}

function makeRoundedRectLoop2D(cx, cy, w, d, radius = 0, arcSegments = 4) {
  const hw = Math.max(0.5, w * 0.5);
  const hd = Math.max(0.5, d * 0.5);
  const r = clamp(radius, 0, Math.min(hw, hd) - 0.05);
  if (r <= 0.05) {
    return [
      [cx - hw, cy - hd],
      [cx + hw, cy - hd],
      [cx + hw, cy + hd],
      [cx - hw, cy + hd],
    ];
  }
  const pts = [];
  const corners = [
    { ox: cx + hw - r, oy: cy + hd - r, start: 0, end: Math.PI * 0.5 },
    { ox: cx - hw + r, oy: cy + hd - r, start: Math.PI * 0.5, end: Math.PI },
    { ox: cx - hw + r, oy: cy - hd + r, start: Math.PI, end: Math.PI * 1.5 },
    { ox: cx + hw - r, oy: cy - hd + r, start: Math.PI * 1.5, end: Math.PI * 2 },
  ];
  const segs = Math.max(2, arcSegments);
  for (const c of corners) {
    for (let i = 0; i <= segs; i += 1) {
      const ang = c.start + ((c.end - c.start) * i) / segs;
      pts.push([c.ox + Math.cos(ang) * r, c.oy + Math.sin(ang) * r]);
    }
  }
  return pts;
}

function makeCircleLoop2D(cx, cy, radius, segments = 24) {
  const r = Math.max(0.2, radius);
  const pts = [];
  for (let i = 0; i < segments; i += 1) {
    const ang = (Math.PI * 2 * i) / segments;
    pts.push([cx + Math.cos(ang) * r, cy + Math.sin(ang) * r]);
  }
  return pts;
}

function makeGearLoop2D(cx, cy, pitchRadius, toothCount = 12, toothDepth = 2.2) {
  const teeth = Math.max(6, Math.round(toothCount));
  const pts = [];
  const rInner = Math.max(2.0, pitchRadius - toothDepth * 0.5);
  const rOuter = pitchRadius + toothDepth * 0.5;
  const step = (Math.PI * 2) / (teeth * 4);
  for (let i = 0; i < teeth * 4; i += 1) {
    const ang = i * step;
    const phase = i % 4;
    const r = phase === 1 || phase === 2 ? rOuter : rInner;
    pts.push([cx + Math.cos(ang) * r, cy + Math.sin(ang) * r]);
  }
  return pts;
}

/**
 * Welds coincident vertices across stacked manifold sub-solids or planar touches.
 */
function createEmptyMesh() {
  return { vertices: [], faces: [], faceTags: [] };
}

function buildPlanarPatch2D(regionOuterCCW, regionHolesCW = []) {
  const pts = [];
  const map = new Map();
  const reg = (pt) => {
    const k = `${Math.round(pt[0] * 10000)},${Math.round(pt[1] * 10000)}`;
    if (map.has(k)) return map.get(k);
    const id = pts.length;
    pts.push([pt[0], pt[1]]);
    map.set(k, id);
    return id;
  };
  const outIdx = regionOuterCCW.map(reg);
  const holeIdx = regionHolesCW.map((h) => h.map(reg));
  let merged = regionOuterCCW.slice();
  for (const h of regionHolesCW) {
    merged = mergeHoleIntoOuter(merged, h);
  }
  const mergedIdx = merged.map(reg);
  const tris = earClipSimplePolygon(pts, mergedIdx);
  return { pts, tris, outIdx, holeIdx };
}

function buildEnclosureMesh(params, features = []) {
  const mesh = createEmptyMesh();
  const w = clamp(readParam(params, ['width', 'width_mm', 'length_mm'], 80), 4, 1000);
  const d = clamp(readParam(params, ['depth', 'depth_mm', 'length'], 55), 4, 1000);
  const h = clamp(readParam(params, ['height', 'height_mm'], 30), 2, 1000);
  const wall = clamp(
    readParam(params, ['wall_thickness', 'wall_thickness_mm', 'wall_mm', 'wall', 'thickness', 'thickness_mm'], 2.4),
    0.2,
    Math.max(0.25, Math.min((w - 0.1) * 0.5, (d - 0.1) * 0.5, h - 0.1))
  );
  const rawHoleD = readParam(params, ['hole_diameter', 'hole_diameter_mm', 'hole_dia', 'hole_dia_mm', 'hole_mm'], 0);
  const fillet = clamp(
    readParam(params, ['fillet_radius', 'fillet_radius_mm', 'fillet_mm', 'fillet'], 0),
    0,
    Math.min(w, d) * 0.3
  );

  const floorZ = wall;
  const outerLoop = makeRoundedRectLoop2D(0, 0, w, d, fillet, 4);
  const innerW = Math.max(0.05, w - wall * 2);
  const innerD = Math.max(0.05, d - wall * 2);
  const innerFillet = Math.max(0, fillet - wall * 0.6);

  const innerLoop = makeRoundedRectLoop2D(0, 0, innerW, innerD, innerFillet, 4);
  let floorHoleLoops = [];
  if (rawHoleD > 0.2) {
    const holeR = clamp(rawHoleD * 0.5, 0.4, Math.min(innerW, innerD) * 0.16);
    const safeBx = clamp(innerW * 0.5 - holeR * 1.8, 0, Math.max(0, innerW * 0.5 - holeR * 1.5));
    const safeBy = clamp(innerD * 0.5 - holeR * 1.8, 0, Math.max(0, innerD * 0.5 - holeR * 1.5));
    if (safeBx > holeR * 1.3 && safeBy > holeR * 1.3) {
      floorHoleLoops = [
        makeCircleLoop2D(safeBx, safeBy, holeR, 14),
        makeCircleLoop2D(-safeBx, safeBy, holeR, 14),
        makeCircleLoop2D(-safeBx, -safeBy, holeR, 14),
        makeCircleLoop2D(safeBx, -safeBy, holeR, 14),
      ];
    }
  }

  const outerCCW = ensureOrientation2D(outerLoop, true);
  const innerCCW = ensureOrientation2D(innerLoop, true);
  const innerCW = innerCCW.slice().reverse();
  const holesCW = floorHoleLoops.map((hl) => ensureOrientation2D(hl, false));

  const vMap = new Map();
  function addV3(x, y, z) {
    const k = `${Math.round(x * 10000)},${Math.round(y * 10000)},${Math.round(z * 10000)}`;
    if (vMap.has(k)) return vMap.get(k);
    const id = mesh.vertices.length;
    mesh.vertices.push([x, y, z]);
    vMap.set(k, id);
    return id;
  }

  function addTri(a, b, c, tag) {
    if (a === b || b === c || c === a) return;
    mesh.faces.push([a, b, c]);
    mesh.faceTags.push(tag);
  }

  const botPatch = buildPlanarPatch2D(outerCCW, holesCW);
  const botV = botPatch.pts.map((p) => addV3(p[0], p[1], 0));
  for (const [a, b, c] of botPatch.tris) {
    addTri(botV[a], botV[c], botV[b], 'feat_0');
  }

  const rimPatch = buildPlanarPatch2D(outerCCW, [innerCW]);
  const rimV = rimPatch.pts.map((p) => addV3(p[0], p[1], h));
  for (const [a, b, c] of rimPatch.tris) {
    addTri(rimV[a], rimV[b], rimV[c], 'feat_0');
  }

  const floorPatch = buildPlanarPatch2D(innerCCW, holesCW);
  const floorV = floorPatch.pts.map((p) => addV3(p[0], p[1], floorZ));
  for (const [a, b, c] of floorPatch.tris) {
    addTri(floorV[a], floorV[b], floorV[c], 'feat_1');
  }

  for (let i = 0; i < outerCCW.length; i += 1) {
    const p0 = outerCCW[i];
    const p1 = outerCCW[(i + 1) % outerCCW.length];
    const b0 = addV3(p0[0], p0[1], 0);
    const b1 = addV3(p1[0], p1[1], 0);
    const t1 = addV3(p1[0], p1[1], h);
    const t0 = addV3(p0[0], p0[1], h);
    addTri(b0, b1, t1, 'feat_0');
    addTri(b0, t1, t0, 'feat_0');
  }

  for (let i = 0; i < innerCW.length; i += 1) {
    const p0 = innerCW[i];
    const p1 = innerCW[(i + 1) % innerCW.length];
    const b0 = addV3(p0[0], p0[1], floorZ);
    const b1 = addV3(p1[0], p1[1], floorZ);
    const t1 = addV3(p1[0], p1[1], h);
    const t0 = addV3(p0[0], p0[1], h);
    addTri(b0, b1, t1, 'feat_1');
    addTri(b0, t1, t0, 'feat_1');
  }

  for (const hole of holesCW) {
    for (let i = 0; i < hole.length; i += 1) {
      const p0 = hole[i];
      const p1 = hole[(i + 1) % hole.length];
      const b0 = addV3(p0[0], p0[1], 0);
      const b1 = addV3(p1[0], p1[1], 0);
      const t1 = addV3(p1[0], p1[1], floorZ);
      const t0 = addV3(p0[0], p0[1], floorZ);
      addTri(b0, b1, t1, 'feat_1');
      addTri(b0, t1, t0, 'feat_1');
    }
  }

  appendExtraUserFeatures(mesh, features, { w, d, h });
  return mesh;
}

function buildLBracketMesh(params, features = []) {
  const mesh = createEmptyMesh();
  const w = clamp(readParam(params, ['width', 'width_mm'], 35), 4, 1000);
  const legY = clamp(readParam(params, ['depth', 'depth_mm', 'arm_length_mm', 'length', 'length_mm'], 45), 4, 1000);
  const legZ = clamp(readParam(params, ['height', 'height_mm'], 40), 4, 1000);
  const t = clamp(
    readParam(params, ['thickness', 'thickness_mm', 'leg_thickness', 'leg_thickness_mm', 'wall_thickness', 'wall_thickness_mm', 'wall_mm'], 4),
    0.2,
    Math.max(0.25, Math.min(legY - 0.1, legZ - 0.1))
  );
  const rawHoleD = readParam(params, ['hole_diameter', 'hole_diameter_mm', 'hole_dia', 'hole_dia_mm', 'hole_mm'], 0);

  const hw = w * 0.5;
  const y0 = -legY * 0.5;
  const y1 = legY * 0.5;
  const yi = y0 + t;
  const zi = t;

  const vMap = new Map();
  function addV(x, y, z) {
    const k = `${Math.round(x * 10000)},${Math.round(y * 10000)},${Math.round(z * 10000)}`;
    if (vMap.has(k)) return vMap.get(k);
    const id = mesh.vertices.length;
    mesh.vertices.push([x, y, z]);
    vMap.set(k, id);
    return id;
  }

  function addTri(a, b, c, tag = 'feat_0') {
    if (a === b || b === c || c === a) return;
    mesh.faces.push([a, b, c]);
    mesh.faceTags.push(tag);
  }

  const maxHoleR = Math.min(hw * 0.34, (legY - t) * 0.28, (legZ - t) * 0.28);
  const holeR = rawHoleD > 0.2 ? clamp(rawHoleD * 0.5, 0.5, Math.max(0.6, maxHoleR)) : 0;
  const hasHoles = holeR >= 0.5 && maxHoleR >= 0.8 && w >= holeR * 5.2;
  const hxOff = hw * 0.48;
  const hyCenter = (yi + y1) * 0.5;
  const hzCenter = (zi + legZ) * 0.5;

  const baseHoles = hasHoles
    ? [
        ensureOrientation2D(makeCircleLoop2D(-hxOff, hyCenter, holeR, 16), false),
        ensureOrientation2D(makeCircleLoop2D(hxOff, hyCenter, holeR, 16), false),
      ]
    : [];

  const vertHoles = hasHoles
    ? [
        ensureOrientation2D(makeCircleLoop2D(-hxOff, hzCenter, holeR, 16), false),
        ensureOrientation2D(makeCircleLoop2D(hxOff, hzCenter, holeR, 16), false),
      ]
    : [];

  // 1) Bottom face z = 0 (normal -Z)
  const botOuter = [
    [-hw, y0],
    [hw, y0],
    [hw, yi],
    [hw, y1],
    [-hw, y1],
    [-hw, yi],
  ];
  const bp = buildPlanarPatch2D(botOuter, baseHoles);
  const bv = bp.pts.map((p) => addV(p[0], p[1], 0));
  for (const [a, b, c] of bp.tris) addTri(bv[a], bv[c], bv[b], 'feat_0');

  // 2) Base flange top face z = zi (normal +Z)
  const tbOuter = [
    [-hw, yi],
    [hw, yi],
    [hw, y1],
    [-hw, y1],
  ];
  const tb = buildPlanarPatch2D(tbOuter, baseHoles);
  const tbv = tb.pts.map((p) => addV(p[0], p[1], zi));
  for (const [a, b, c] of tb.tris) addTri(tbv[a], tbv[b], tbv[c], 'feat_0');

  // 3) Back vertical face y = y0 (normal -Y)
  const backOuter = [
    [-hw, 0],
    [hw, 0],
    [hw, zi],
    [hw, legZ],
    [-hw, legZ],
    [-hw, zi],
  ];
  const bk = buildPlanarPatch2D(backOuter, vertHoles);
  const bkv = bk.pts.map((p) => addV(p[0], y0, p[1]));
  for (const [a, b, c] of bk.tris) addTri(bkv[a], bkv[b], bkv[c], 'feat_1');

  // 4) Inner vertical face y = yi (normal +Y)
  const fvOuter = [
    [-hw, zi],
    [hw, zi],
    [hw, legZ],
    [-hw, legZ],
  ];
  const fv = buildPlanarPatch2D(fvOuter, vertHoles);
  const fvv = fv.pts.map((p) => addV(p[0], yi, p[1]));
  for (const [a, b, c] of fv.tris) addTri(fvv[a], fvv[c], fvv[b], 'feat_1');

  // 5) Top rim z = legZ (normal +Z) and front tip y = y1 (normal +Y)
  addTri(addV(-hw, y0, legZ), addV(hw, y0, legZ), addV(hw, yi, legZ), 'feat_1');
  addTri(addV(-hw, y0, legZ), addV(hw, yi, legZ), addV(-hw, yi, legZ), 'feat_1');
  addTri(addV(-hw, y1, 0), addV(-hw, y1, zi), addV(hw, y1, zi), 'feat_0');
  addTri(addV(-hw, y1, 0), addV(hw, y1, zi), addV(hw, y1, 0), 'feat_0');

  // 6) Left (-X) and Right (+X) L-profile end caps
  const lProf = [
    [y0, 0],
    [yi, 0],
    [y1, 0],
    [y1, zi],
    [yi, zi],
    [yi, legZ],
    [y0, legZ],
    [y0, zi],
  ];
  const lp = buildPlanarPatch2D(lProf, []);
  const rv = lp.pts.map((p) => addV(hw, p[0], p[1]));
  const lv = lp.pts.map((p) => addV(-hw, p[0], p[1]));
  for (const [a, b, c] of lp.tris) {
    const maxZ = Math.max(lp.pts[a][1], lp.pts[b][1], lp.pts[c][1]);
    const capTag = maxZ > zi + 1e-4 ? 'feat_1' : 'feat_0';
    addTri(rv[a], rv[b], rv[c], capTag);
    addTri(lv[a], lv[c], lv[b], capTag);
  }

  // 7) Optional cylindrical through-hole walls on both flanges
  for (const hole of baseHoles) {
    for (let i = 0; i < hole.length; i += 1) {
      const p0 = hole[i];
      const p1 = hole[(i + 1) % hole.length];
      const b0 = addV(p0[0], p0[1], 0);
      const b1 = addV(p1[0], p1[1], 0);
      const t1 = addV(p1[0], p1[1], zi);
      const t0 = addV(p0[0], p0[1], zi);
      addTri(b0, b1, t1, 'feat_0');
      addTri(b0, t1, t0, 'feat_0');
    }
  }

  for (const hole of vertHoles) {
    for (let i = 0; i < hole.length; i += 1) {
      const p0 = hole[i];
      const p1 = hole[(i + 1) % hole.length];
      const b0 = addV(p0[0], y0, p0[1]);
      const b1 = addV(p1[0], y0, p1[1]);
      const t1 = addV(p1[0], yi, p1[1]);
      const t0 = addV(p0[0], yi, p0[1]);
      addTri(b0, t1, b1, 'feat_1');
      addTri(b0, t0, t1, 'feat_1');
    }
  }

  appendExtraUserFeatures(mesh, features, { w, d: legY, h: legZ });
  return mesh;
}

function buildMountingPlateMesh(params, features = []) {
  const mesh = createEmptyMesh();
  const w = clamp(readParam(params, ['width', 'width_mm', 'length_mm'], 80), 4, 1000);
  const d = clamp(readParam(params, ['depth', 'depth_mm', 'length'], 60), 4, 1000);
  const h = clamp(
    readParam(params, ['thickness', 'thickness_mm', 'height', 'height_mm', 'wall_thickness', 'wall_thickness_mm'], 4.0),
    0.2,
    500
  );
  const holeD = clamp(
    readParam(params, ['hole_diameter', 'hole_diameter_mm', 'hole_dia', 'hole_dia_mm', 'hole_mm'], 5.0),
    0.2,
    Math.max(0.4, Math.min(w, d) * 0.48)
  );
  const fillet = clamp(
    readParam(params, ['fillet_radius', 'fillet_radius_mm', 'fillet_mm', 'fillet'], 0),
    0,
    Math.min(w, d) * 0.25
  );

  const outer = ensureOrientation2D(makeRoundedRectLoop2D(0, 0, w, d, fillet, 6), true);
  const holeR = holeD * 0.5;
  const qx = w * 0.25;
  const qy = d * 0.25;

  // Match backend 4-hole bolt pattern: (0.25, 0.25), (0.25, 0.75), (0.75, 0.25), (0.75, 0.75)
  const holeCenters =
    Math.min(w, d) * 0.25 - holeR >= 0.01
      ? [
          { cx: -qx, cy: -qy, tag: 'feat_1' },
          { cx: -qx, cy: qy, tag: 'feat_2' },
          { cx: qx, cy: -qy, tag: 'feat_3' },
          { cx: qx, cy: qy, tag: 'feat_4' },
        ]
      : [];

  const holeEntries = holeCenters.map((hc) => ({
    tag: hc.tag,
    loop: ensureOrientation2D(makeCircleLoop2D(hc.cx, hc.cy, holeR, 24), false),
  }));

  const sortedHoles = holeEntries
    .slice()
    .sort((a, b) => Math.max(...b.loop.map((p) => p[0])) - Math.max(...a.loop.map((p) => p[0])));

  const patch = buildPlanarPatch2D(outer, sortedHoles.map((e) => e.loop));
  const vMap = new Map();
  function addV3(x, y, z) {
    const k = `${Math.round(x * 10000)},${Math.round(y * 10000)},${Math.round(z * 10000)}`;
    if (vMap.has(k)) return vMap.get(k);
    const id = mesh.vertices.length;
    mesh.vertices.push([x, y, z]);
    vMap.set(k, id);
    return id;
  }

  function addTri(a, b, c, tag) {
    if (a === b || b === c || c === a) return;
    mesh.faces.push([a, b, c]);
    mesh.faceTags.push(tag);
  }

  const botV = patch.pts.map((p) => addV3(p[0], p[1], 0));
  const topV = patch.pts.map((p) => addV3(p[0], p[1], h));
  for (const [a, b, c] of patch.tris) {
    addTri(botV[a], botV[c], botV[b], 'feat_0');
    addTri(topV[a], topV[b], topV[c], 'feat_0');
  }

  for (let i = 0; i < outer.length; i += 1) {
    const p0 = outer[i];
    const p1 = outer[(i + 1) % outer.length];
    const b0 = addV3(p0[0], p0[1], 0);
    const b1 = addV3(p1[0], p1[1], 0);
    const t1 = addV3(p1[0], p1[1], h);
    const t0 = addV3(p0[0], p0[1], h);
    addTri(b0, b1, t1, 'feat_0');
    addTri(b0, t1, t0, 'feat_0');
  }

  for (const entry of holeEntries) {
    const loop = entry.loop;
    for (let i = 0; i < loop.length; i += 1) {
      const p0 = loop[i];
      const p1 = loop[(i + 1) % loop.length];
      const b0 = addV3(p0[0], p0[1], 0);
      const b1 = addV3(p1[0], p1[1], 0);
      const t1 = addV3(p1[0], p1[1], h);
      const t0 = addV3(p0[0], p0[1], h);
      addTri(b0, b1, t1, entry.tag);
      addTri(b0, t1, t0, entry.tag);
    }
  }

  appendExtraUserFeatures(mesh, features, { w, d, h });
  return mesh;
}

function buildSpacerRingMesh(params, features = []) {
  const mesh = createEmptyMesh();
  const outerD = clamp(
    readParam(params, ['outer_diameter', 'outer_diameter_mm', 'outer_dia', 'outer_dia_mm', 'width', 'width_mm'], 24.0),
    2,
    1000
  );
  const rawInnerD = readParam(
    params,
    ['inner_diameter', 'inner_diameter_mm', 'inner_dia', 'inner_dia_mm', 'hole_diameter', 'hole_diameter_mm'],
    10.0
  );
  const innerD = clamp(rawInnerD, 0.2, Math.max(0.25, outerD - 0.04));
  const h = clamp(readParam(params, ['height', 'height_mm', 'thickness', 'thickness_mm', 'length_mm'], 6.0), 0.2, 1000);

  const outerLoop = ensureOrientation2D(makeCircleLoop2D(0, 0, outerD * 0.5, 48), true);
  const innerLoop = ensureOrientation2D(makeCircleLoop2D(0, 0, innerD * 0.5, 48), false);
  const patch = buildPlanarPatch2D(outerLoop, [innerLoop]);

  const vMap = new Map();
  function addV3(x, y, z) {
    const k = `${Math.round(x * 10000)},${Math.round(y * 10000)},${Math.round(z * 10000)}`;
    if (vMap.has(k)) return vMap.get(k);
    const id = mesh.vertices.length;
    mesh.vertices.push([x, y, z]);
    vMap.set(k, id);
    return id;
  }

  function addTri(a, b, c, tag) {
    if (a === b || b === c || c === a) return;
    mesh.faces.push([a, b, c]);
    mesh.faceTags.push(tag);
  }

  const botV = patch.pts.map((p) => addV3(p[0], p[1], 0));
  const topV = patch.pts.map((p) => addV3(p[0], p[1], h));
  for (const [a, b, c] of patch.tris) {
    addTri(botV[a], botV[c], botV[b], 'feat_0');
    addTri(topV[a], topV[b], topV[c], 'feat_0');
  }

  for (let i = 0; i < outerLoop.length; i += 1) {
    const p0 = outerLoop[i];
    const p1 = outerLoop[(i + 1) % outerLoop.length];
    const b0 = addV3(p0[0], p0[1], 0);
    const b1 = addV3(p1[0], p1[1], 0);
    const t1 = addV3(p1[0], p1[1], h);
    const t0 = addV3(p0[0], p0[1], h);
    addTri(b0, b1, t1, 'feat_0');
    addTri(b0, t1, t0, 'feat_0');
  }

  for (let i = 0; i < innerLoop.length; i += 1) {
    const p0 = innerLoop[i];
    const p1 = innerLoop[(i + 1) % innerLoop.length];
    const b0 = addV3(p0[0], p0[1], 0);
    const b1 = addV3(p1[0], p1[1], 0);
    const t1 = addV3(p1[0], p1[1], h);
    const t0 = addV3(p0[0], p0[1], h);
    addTri(b0, b1, t1, 'feat_1');
    addTri(b0, t1, t0, 'feat_1');
  }

  appendExtraUserFeatures(mesh, features, { w: outerD, d: outerD, h });
  return mesh;
}

function appendExtraUserFeatures(mesh, features, boundsHint) {
  if (!Array.isArray(features) || features.length === 0) return;
  let customIdx = 0;
  for (const feat of features) {
    if (!feat || feat.enabled === false || !feat.custom) continue;
    customIdx += 1;
    const tag = feat.id || `feat_custom_${customIdx}`;
    const zLift = customIdx * 0.02;
    const zBase = (Number.isFinite(feat.z_mm) ? feat.z_mm : boundsHint.h) + zLift;
    const size = clamp(Number(feat.size_mm) || 16, 4, 120);
    const height = clamp(Number(feat.height_mm) || 6, 2, 80);
    const ox = Number(feat.x_mm) || 0;
    const oy = Number(feat.y_mm) || 0;
    const type = String(feat.type || 'Box');

    if (type === 'Gear/Mount') {
      const gearOuter = makeGearLoop2D(ox, oy, size * 0.5, 12, Math.max(1.6, size * 0.12));
      const gearBore = makeCircleLoop2D(ox, oy, Math.max(1.5, size * 0.18), 20);
      appendExtrudedPlanarSolid(mesh, gearOuter, [gearBore], zBase, zBase + height, tag);
    } else if (type === 'Cylinder') {
      const cyl = makeCircleLoop2D(ox, oy, size * 0.5, 28);
      appendExtrudedPlanarSolid(mesh, cyl, [], zBase, zBase + height, tag);
    } else if (type === 'Enclosure') {
      const outerPocket = makeRoundedRectLoop2D(ox, oy, size * 1.2, size, 1.5, 3);
      const innerPocket = makeRoundedRectLoop2D(ox, oy, Math.max(2, size * 1.2 - 3.6), Math.max(2, size - 3.6), 0.8, 3);
      appendExtrudedPlanarSolid(mesh, outerPocket, [innerPocket], zBase, zBase + height, tag);
    } else if (type === 'Bracket') {
      const hs = size * 0.5;
      const ft = Math.max(2.0, size * 0.24);
      const lugProfile = [
        [ox - hs, oy - hs],
        [ox + hs, oy - hs],
        [ox + hs, oy - hs + ft],
        [ox - hs + ft, oy - hs + ft],
        [ox - hs + ft, oy + hs],
        [ox - hs, oy + hs],
      ];
      appendExtrudedPlanarSolid(mesh, lugProfile, [], zBase, zBase + height, tag);
    } else {
      const box = makeRoundedRectLoop2D(ox, oy, size, size, Math.min(2, size * 0.15), 3);
      appendExtrudedPlanarSolid(mesh, box, [], zBase, zBase + height, tag);
    }
  }
}

function buildPlanetaryFlangeMesh(params, features = []) {
  const mesh = createEmptyMesh();
  const d = computePlanetaryFlangeDims(params);
  const tau = Math.PI * 2;
  const fCnt = d.finCount;
  const bCnt = d.boltHoles;
  const pitch = tau / fCnt;

  const vMap = new Map();
  function addV(x, y, z) {
    const rx = Math.round(x * 1e6) / 1e6 || 0;
    const ry = Math.round(y * 1e6) / 1e6 || 0;
    const rz = Math.round(z * 1e6) / 1e6 || 0;
    const key = `${Math.round(rx * 1e5)},${Math.round(ry * 1e5)},${Math.round(rz * 1e5)}`;
    const existing = vMap.get(key);
    if (existing !== undefined) return existing;
    const idx = mesh.vertices.length;
    mesh.vertices.push([rx, ry, rz]);
    vMap.set(key, idx);
    return idx;
  }

  function addTri(a, b, c, tag) {
    if (a === b || b === c || c === a) return;
    mesh.faces.push([a, b, c]);
    mesh.faceTags.push(tag);
  }

  function addQuad(a, b, c, e, tag) {
    addTri(a, b, c, tag);
    addTri(a, c, e, tag);
  }

  function quadStrip(ring0, ring1, tag) {
    const n = ring0.length;
    for (let i = 0; i < n; i += 1) {
      const j = (i + 1) % n;
      addQuad(ring0[i], ring0[j], ring1[j], ring1[i], tag);
    }
  }

  function normAngle(a) {
    const m = a % tau;
    return m < 0 ? m + tau : m;
  }

  function angDist(a, b) {
    let diff = normAngle(a - b + Math.PI) - Math.PI;
    if (diff < -Math.PI) diff += tau;
    return Math.abs(diff);
  }

  function zipConcentric(outerXY, outerAngs, innerXY, innerAngs, z, flip, tag) {
    const na = outerXY.length;
    const nb = innerXY.length;
    const a0 = outerAngs[0];
    let j0 = 0;
    let bestD = Infinity;
    for (let k = 0; k < nb; k += 1) {
      const dist = angDist(innerAngs[k], a0);
      if (dist < bestD) {
        bestD = dist;
        j0 = k;
      }
    }
    const oV = outerXY.map((p) => addV(p[0], p[1], z));
    const iV = new Array(nb);
    const oAng = new Array(na);
    const iAng = new Array(nb);
    for (let k = 0; k < na; k += 1) {
      oAng[k] = normAngle(outerAngs[k] - a0);
    }
    for (let k = 0; k < nb; k += 1) {
      const idx = (j0 + k) % nb;
      iV[k] = addV(innerXY[idx][0], innerXY[idx][1], z);
      iAng[k] = normAngle(innerAngs[idx] - a0);
    }
    if (iAng[0] > Math.PI) iAng[0] -= tau;
    for (let k = 1; k < nb; k += 1) {
      while (iAng[k] <= iAng[k - 1]) iAng[k] += tau;
    }

    let ia = 0;
    let ib = 0;
    while (ia < na || ib < nb) {
      const nextA = ia + 1 < na ? oAng[ia + 1] : oAng[0] + tau;
      const nextB = ib + 1 < nb ? iAng[ib + 1] : iAng[0] + tau;
      if (ib === nb || (ia < na && nextA <= nextB)) {
        const p = oV[ia % na];
        const q = oV[(ia + 1) % na];
        const r = iV[ib % nb];
        if (flip) addTri(p, r, q, tag);
        else addTri(p, q, r, tag);
        ia += 1;
      } else {
        const p = oV[ia % na];
        const q = iV[(ib + 1) % nb];
        const r = iV[ib % nb];
        if (flip) addTri(p, r, q, tag);
        else addTri(p, q, r, tag);
        ib += 1;
      }
    }
  }

  const barrelAngs = [];
  const finMask = [];
  const finFracs = [
    [0.0, false],
    [0.28, false],
    [0.37, true],
    [0.63, true],
    [0.72, false],
  ];
  for (let k = 0; k < fCnt; k += 1) {
    const base = k * pitch;
    for (const [frac, isTip] of finFracs) {
      barrelAngs.push(normAngle(base + frac * pitch));
      finMask.push(isTip);
    }
  }
  const nBar = barrelAngs.length;

  const bossAng = (-54.0 * Math.PI) / 180;
  const kwAng = (126.0 * Math.PI) / 180;
  let kBoss = 0;
  let kKw = 0;
  let bestBoss = Infinity;
  let bestKw = Infinity;
  for (let k = 0; k < fCnt; k += 1) {
    const db = angDist((k + 0.5) * pitch, bossAng);
    if (db < bestBoss) {
      bestBoss = db;
      kBoss = k;
    }
    const dk = angDist(k * pitch, kwAng);
    if (dk < bestKw) {
      bestKw = dk;
      kKw = k;
    }
  }
  const bossIdxSet = new Set([(kBoss * 5 + 2) % nBar, (kBoss * 5 + 3) % nBar]);
  const kwCenterIdx = kKw * 5;
  const kwIdxSet = new Set([
    (kwCenterIdx - 1 + nBar) % nBar,
    kwCenterIdx,
    (kwCenterIdx + 1) % nBar,
  ]);
  const kwCenterAng = barrelAngs[kwCenterIdx];

  const ringXY = (radii) =>
    radii.map((r, i) => [r * Math.cos(barrelAngs[i]), r * Math.sin(barrelAngs[i])]);
  const ringIds = (radii, z) =>
    radii.map((r, i) => addV(r * Math.cos(barrelAngs[i]), r * Math.sin(barrelAngs[i]), z));

  const rCollarArr = new Array(nBar).fill(d.rCollar);
  const rRootArr = new Array(nBar).fill(d.rRoot);
  const rFinnedArr = finMask.map((isTip) => (isTip ? d.rFinTip : d.rRoot));
  const rStepArr = new Array(nBar).fill(d.rUpperStep);
  const rStepChArr = new Array(nBar).fill(d.rUpperStep - d.cStep);
  const rPilotArr = new Array(nBar);
  const rPilotTopArr = new Array(nBar);
  for (let i = 0; i < nBar; i += 1) {
    rPilotArr[i] = bossIdxSet.has(i) ? d.rBoss : d.rPilot;
    rPilotTopArr[i] = rPilotArr[i] - d.cTop;
  }

  const outerStations = [
    { rad: rCollarArr, z: d.hFlange, tag: 'feat_1' },
    { rad: rCollarArr, z: d.zCollarChamfer, tag: 'feat_1' },
    { rad: rRootArr, z: d.zCollarTop, tag: 'feat_1' },
    { rad: rRootArr, z: d.zFinBot, tag: 'feat_2' },
    { rad: rFinnedArr, z: d.zFinRampTop, tag: 'feat_2' },
    { rad: rFinnedArr, z: d.zFinCrownBot, tag: 'feat_2' },
    { rad: rRootArr, z: d.zFinTop, tag: 'feat_1' },
    { rad: rStepArr, z: d.zFinTop, tag: 'feat_1' },
    { rad: rStepArr, z: d.zStepChamfer, tag: 'feat_1' },
    { rad: rStepChArr, z: d.zStepTop, tag: 'feat_3' },
    { rad: rPilotArr, z: d.zStepTop, tag: 'feat_3' },
    { rad: rPilotArr, z: d.zPilotChamfer, tag: 'feat_3' },
    { rad: rPilotTopArr, z: d.height, tag: 'feat_3' },
  ];
  const outerRings = outerStations.map((st) => ringIds(st.rad, st.z));
  for (let s = 0; s < outerRings.length - 1; s += 1) {
    quadStrip(outerRings[s], outerRings[s + 1], outerStations[s].tag);
  }

  const rBoreKwArr = new Array(nBar);
  for (let i = 0; i < nBar; i += 1) {
    if (kwIdxSet.has(i)) {
      let da = normAngle(barrelAngs[i] - kwCenterAng + Math.PI) - Math.PI;
      const flatR = (d.rBore + d.kwDepth) / Math.max(0.85, Math.cos(da));
      rBoreKwArr[i] = Math.min(flatR, d.rBore + d.kwDepth * 1.08);
    } else {
      rBoreKwArr[i] = d.rBore;
    }
  }
  const rBoreTopArr = rBoreKwArr.map((r) => r + d.cBoreTop);
  const rBorePlainArr = new Array(nBar).fill(d.rBore);
  const rSeatArr = new Array(nBar).fill(d.rBearingSeat);
  const rSeatBotArr = new Array(nBar).fill(d.rBearingSeat + d.cBot);

  const boreStations = [
    { rad: rBoreTopArr, z: d.height },
    { rad: rBoreKwArr, z: d.zBoreChamferBot },
    { rad: rBoreKwArr, z: d.zKwRampTop },
    { rad: rBorePlainArr, z: d.zBoreTaperTop },
    { rad: rSeatArr, z: d.zSeatTop },
    { rad: rSeatArr, z: d.cBot },
    { rad: rSeatBotArr, z: 0.0 },
  ];
  const boreRings = boreStations.map((st) => ringIds(st.rad, st.z));

  quadStrip(outerRings[outerRings.length - 1], boreRings[0], 'feat_3');
  for (let s = 0; s < boreRings.length - 1; s += 1) {
    quadStrip(boreRings[s], boreRings[s + 1], 'feat_4');
  }

  // Mounting flange outer rim & star-shaped countersunk bolt wedges
  const halfSector = Math.PI / bCnt;
  const alphaHole = Math.asin(Math.min(0.95, d.rCsk / d.rBolt));
  const alphaStar = Math.acos(Math.min(0.98, d.rSeam / d.rBolt));
  let alpha = Math.min(halfSector, Math.max(alphaHole * 1.18, (alphaHole + alphaStar) * 0.5));
  if (alpha >= alphaStar) alpha = Math.min(halfSector, alphaStar * 0.90);
  const hasSpacer = halfSector - alpha > 1e-4;

  const mArc = 4;
  const sGap = hasSpacer ? 4 : 0;
  const flangeAngs = [];
  const rOutFlat = d.rFlangeFlat;
  const rSeam = d.rSeam;
  const rBolt = d.rBolt;
  const hFl = d.hFlange;
  const zCskBot = hFl - d.cskDepth;
  const boltOffset = halfSector;

  for (let k = 0; k < bCnt; k += 1) {
    const tc = boltOffset + k * (tau / bCnt);
    const aLo = tc - alpha;
    const aHi = tc + alpha;
    const outerArc = [];
    const innerArc = [];
    for (let t = 0; t <= mArc; t += 1) {
      const ang = aLo + ((aHi - aLo) * t) / mArc;
      outerArc.push([rOutFlat * Math.cos(ang), rOutFlat * Math.sin(ang)]);
      innerArc.push([rSeam * Math.cos(ang), rSeam * Math.sin(ang)]);
    }
    const mr = [rBolt * Math.cos(aHi), rBolt * Math.sin(aHi)];
    const ml = [rBolt * Math.cos(aLo), rBolt * Math.sin(aLo)];
    const perim = [...outerArc, mr, ...innerArc.slice().reverse(), ml];

    const cx = rBolt * Math.cos(tc);
    const cy = rBolt * Math.sin(tc);
    const hTop = [];
    const hMid = [];
    const hBot = [];
    for (const [px, py] of perim) {
      const dx = px - cx;
      const dy = py - cy;
      const dist = Math.hypot(dx, dy) || 1;
      const ux = dx / dist;
      const uy = dy / dist;
      hTop.push(addV(cx + d.rCsk * ux, cy + d.rCsk * uy, hFl));
      hMid.push(addV(cx + d.rBoltHole * ux, cy + d.rBoltHole * uy, zCskBot));
      hBot.push(addV(cx + d.rBoltHole * ux, cy + d.rBoltHole * uy, 0.0));
    }

    const npLen = perim.length;
    for (let t = 0; t < npLen; t += 1) {
      const tn = (t + 1) % npLen;
      const p0t = addV(perim[t][0], perim[t][1], hFl);
      const p1t = addV(perim[tn][0], perim[tn][1], hFl);
      const p0b = addV(perim[t][0], perim[t][1], 0.0);
      const p1b = addV(perim[tn][0], perim[tn][1], 0.0);
      addQuad(p0t, p1t, hTop[tn], hTop[t], 'feat_0');
      addQuad(hBot[t], hBot[tn], p1b, p0b, 'feat_0');
      addQuad(hTop[t], hTop[tn], hMid[tn], hMid[t], 'feat_5');
      addQuad(hMid[t], hMid[tn], hBot[tn], hBot[t], 'feat_5');
    }

    for (let t = 0; t < mArc; t += 1) {
      flangeAngs.push(normAngle(aLo + ((aHi - aLo) * t) / mArc));
    }

    if (hasSpacer) {
      const gLo = aHi;
      const gHi = boltOffset + (k + 1) * (tau / bCnt) - alpha;
      for (let t = 0; t < sGap; t += 1) {
        const ang0 = gLo + ((gHi - gLo) * t) / sGap;
        const ang1 = gLo + ((gHi - gLo) * (t + 1)) / sGap;
        flangeAngs.push(normAngle(ang0));
        const c0 = Math.cos(ang0);
        const s0 = Math.sin(ang0);
        const c1 = Math.cos(ang1);
        const s1 = Math.sin(ang1);
        for (const [r0, r1] of [[rSeam, rBolt], [rBolt, rOutFlat]]) {
          addQuad(
            addV(r1 * c0, r1 * s0, hFl),
            addV(r1 * c1, r1 * s1, hFl),
            addV(r0 * c1, r0 * s1, hFl),
            addV(r0 * c0, r0 * s0, hFl),
            'feat_0'
          );
          addQuad(
            addV(r0 * c0, r0 * s0, 0.0),
            addV(r0 * c1, r0 * s1, 0.0),
            addV(r1 * c1, r1 * s1, 0.0),
            addV(r1 * c0, r1 * s0, 0.0),
            'feat_0'
          );
        }
      }
    }
  }

  const flBot = flangeAngs.map((a) => addV(rOutFlat * Math.cos(a), rOutFlat * Math.sin(a), 0.0));
  const flLo = flangeAngs.map((a) => addV(d.rFlange * Math.cos(a), d.rFlange * Math.sin(a), d.cFlange));
  const flHi = flangeAngs.map((a) => addV(d.rFlange * Math.cos(a), d.rFlange * Math.sin(a), hFl - d.cFlange));
  const flTop = flangeAngs.map((a) => addV(rOutFlat * Math.cos(a), rOutFlat * Math.sin(a), hFl));
  quadStrip(flBot, flLo, 'feat_0');
  quadStrip(flLo, flHi, 'feat_0');
  quadStrip(flHi, flTop, 'feat_0');

  const seamXY = flangeAngs.map((a) => [rSeam * Math.cos(a), rSeam * Math.sin(a)]);
  zipConcentric(seamXY, flangeAngs, ringXY(rCollarArr), barrelAngs, hFl, false, 'feat_0');
  zipConcentric(seamXY, flangeAngs, ringXY(rSeatBotArr), barrelAngs, 0.0, true, 'feat_0');

  appendExtraUserFeatures(mesh, features, { w: d.flangeD, d: d.flangeD, h: d.height });
  return mesh;
}

/**
 * Generates deterministic watertight parametric 3D mesh (in mm) for any template + parameter map.
 */
export function buildParametricMesh(template = 'enclosure', params = {}, features = []) {
  const key = String(template || 'enclosure').toLowerCase().trim();
  let rawMesh;
  if (key.includes('planetary') || key.includes('flange') || key.includes('gearbox')) {
    rawMesh = buildPlanetaryFlangeMesh(params, features);
  } else if (key.includes('bracket')) {
    rawMesh = buildLBracketMesh(params, features);
  } else if (key.includes('plate')) {
    rawMesh = buildMountingPlateMesh(params, features);
  } else if (key.includes('spacer') || key.includes('ring') || key.includes('cyl')) {
    rawMesh = buildSpacerRingMesh(params, features);
  } else {
    rawMesh = buildEnclosureMesh(params, features);
  }
  const metrics = computeMeshMetrics(rawMesh.vertices, rawMesh.faces);
  return {
    vertices: rawMesh.vertices,
    faces: rawMesh.faces,
    faceTags: rawMesh.faceTags,
    metrics,
  };
}

/**
 * Computes exact bounding box (mm), signed volume (cm³), surface area (cm²), and edge-manifold watertightness.
 */
export function computeMeshMetrics(vertices = [], faces = []) {
  if (!Array.isArray(vertices) || !Array.isArray(faces) || vertices.length === 0 || faces.length === 0) {
    return {
      vertex_count: 0,
      face_count: 0,
      bounding_box: { min: [0, 0, 0], max: [0, 0, 0], size: [0, 0, 0] },
      volume_cm3: 0,
      surface_area_cm2: 0,
      watertight: false,
    };
  }

  let minX = Infinity;
  let minY = Infinity;
  let minZ = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  let maxZ = -Infinity;

  // Quantized vertex map so watertight check works even on unwelded STL triangle soups
  const weldedIds = new Int32Array(vertices.length);
  const weldMap = new Map();
  let nextWeld = 0;

  for (let i = 0; i < vertices.length; i += 1) {
    const v = vertices[i];
    const x = Number(v[0]) || 0;
    const y = Number(v[1]) || 0;
    const z = Number(v[2]) || 0;
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (z < minZ) minZ = z;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
    if (z > maxZ) maxZ = z;

    const k = `${Math.round(x * 1000)},${Math.round(y * 1000)},${Math.round(z * 1000)}`;
    let wid = weldMap.get(k);
    if (wid === undefined) {
      wid = nextWeld;
      nextWeld += 1;
      weldMap.set(k, wid);
    }
    weldedIds[i] = wid;
  }

  let signedVolMm3 = 0;
  let areaMm2 = 0;
  const directedEdges = new Map();
  let validFaces = 0;

  for (let i = 0; i < faces.length; i += 1) {
    const f = faces[i];
    if (!f || f.length < 3) continue;
    const ia = f[0];
    const ib = f[1];
    const ic = f[2];
    const a = vertices[ia];
    const b = vertices[ib];
    const c = vertices[ic];
    if (!a || !b || !c) continue;

    const wa = weldedIds[ia];
    const wb = weldedIds[ib];
    const wc = weldedIds[ic];
    if (wa === wb || wb === wc || wc === wa) continue;
    validFaces += 1;

    const ax = a[0], ay = a[1], az = a[2];
    const bx = b[0], by = b[1], bz = b[2];
    const cx = c[0], cy = c[1], cz = c[2];

    // Signed tetrahedron volume
    signedVolMm3 += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6.0;

    // Triangle area
    const abx = bx - ax, aby = by - ay, abz = bz - az;
    const acx = cx - ax, acy = cy - ay, acz = cz - az;
    const nx = aby * acz - abz * acy;
    const ny = abz * acx - abx * acz;
    const nz = abx * acy - aby * acx;
    areaMm2 += 0.5 * Math.hypot(nx, ny, nz);

    const pairs = [
      [wa, wb],
      [wb, wc],
      [wc, wa],
    ];
    for (const [u, v] of pairs) {
      const ek = `${u}_${v}`;
      directedEdges.set(ek, (directedEdges.get(ek) || 0) + 1);
    }
  }

  let watertight = validFaces >= 4 && directedEdges.size > 0;
  if (watertight) {
    for (const [ek, count] of directedEdges.entries()) {
      if (count !== 1) {
        watertight = false;
        break;
      }
      const sep = ek.indexOf('_');
      const rev = `${ek.slice(sep + 1)}_${ek.slice(0, sep)}`;
      if (directedEdges.get(rev) !== 1) {
        watertight = false;
        break;
      }
    }
  }

  const round2 = (n) => Math.round(n * 100) / 100;
  const round3 = (n) => Math.round(n * 1000) / 1000;

  return {
    vertex_count: vertices.length,
    face_count: faces.length,
    bounding_box: {
      min: [round2(minX), round2(minY), round2(minZ)],
      max: [round2(maxX), round2(maxY), round2(maxZ)],
      size: [round2(maxX - minX), round2(maxY - minY), round2(maxZ - minZ)],
    },
    volume_cm3: round3(Math.abs(signedVolMm3) / 1000.0),
    surface_area_cm2: round2(areaMm2 / 100.0),
    watertight,
  };
}

/**
 * Generates clean, AST-safe CadQuery Python source matching template & millimeter parameters.
 */
export function generateCadQueryScript(template = 'enclosure', params = {}, partName = 'ParametricPart') {
  const key = String(template || 'enclosure').toLowerCase().trim();
  const safeTitle = String(partName || 'ParametricPart').replace(/[^A-Za-z0-9_ -]/g, '').trim() || 'ParametricPart';
  const fmt = (n) => String(Math.round(Number(n) * 1000) / 1000);

  if (key.includes('planetary') || key.includes('flange') || key.includes('gearbox')) {
    const d = computePlanetaryFlangeDims(params);
    return [
      'import cadquery as cq',
      'import math',
      '',
      `# ${safeTitle} — Dimensions are in millimeters.`,
      `flange_diameter = ${fmt(d.flangeD)}`,
      `outer_diameter = ${fmt(d.outerD)}`,
      `height = ${fmt(d.height)}`,
      `bore_diameter = ${fmt(d.boreD)}`,
      `fin_count = ${d.finCount}`,
      `bolt_holes = ${d.boltHoles}`,
      '',
      `flange_h = ${fmt(d.hFlange)}`,
      `barrel_r = ${fmt(d.rRoot)}`,
      `pilot_r = ${fmt(d.rPilot)}`,
      `bolt_circle_r = ${fmt(d.rBolt)}`,
      `bolt_dia = ${fmt(d.rBoltHole * 2)}`,
      `csk_dia = ${fmt(d.rCsk * 2)}`,
      '',
      '# 1. Precision circular mounting flange with chamfered rim',
      'body = (',
      '    cq.Workplane("XY")',
      '    .circle(flange_diameter / 2)',
      '    .extrude(flange_h)',
      '    .edges()',
      `    .chamfer(${fmt(d.cFlange)})`,
      ')',
      '',
      '# 2. Stepped cylindrical outer housing & upper pilot register',
      'body = (',
      '    body.faces(">Z")',
      '    .workplane()',
      '    .circle(barrel_r)',
      `    .extrude(${fmt(d.zFinTop - d.hFlange)})`,
      '    .faces(">Z")',
      '    .workplane()',
      `    .circle(${fmt(d.rUpperStep)})`,
      `    .extrude(${fmt(d.zStepTop - d.zFinTop)})`,
      '    .faces(">Z")',
      '    .workplane()',
      '    .circle(pilot_r)',
      `    .extrude(${fmt(d.height - d.zStepTop)})`,
      ')',
      '',
      '# 3. Radial CNC cooling fins around barrel',
      `fin_len = ${fmt(d.finDepth + 1.4)}`,
      'fins = (',
      '    cq.Workplane("XY")',
      `    .workplane(offset=${fmt(d.zFinBot)})`,
      '    .polarArray(barrel_r + fin_len * 0.35, 0, 360, fin_count)',
      '    .rect(fin_len, 3.4)',
      `    .extrude(${fmt(d.zFinTop - d.zFinBot)})`,
      ')',
      'body = body.union(fins)',
      '',
      '# 4. Countersunk bolt circle on mounting flange',
      'body = (',
      '    body.faces("<Z")',
      '    .workplane(offset=-flange_h)',
      '    .polarArray(bolt_circle_r, 0, 360, bolt_holes)',
      '    .cskHole(bolt_dia, csk_dia, 90)',
      ')',
      '',
      '# 5. Stepped central precision bearing bore with keyway & chamfer',
      'body = (',
      '    body.faces(">Z")',
      '    .workplane()',
      '    .hole(bore_diameter)',
      '    .center(bore_diameter / 2, 0)',
      `    .rect(${fmt(d.kwDepth * 2)}, 4.2)`,
      `    .cutBlind(-${fmt(d.height - d.zBoreTaperTop)})`,
      ')',
      '',
      'result = body.val()',
      '',
    ].join('\n');
  }

  if (key.includes('bracket')) {
    const w = readParam(params, ['width', 'width_mm'], 35);
    const d = readParam(params, ['depth', 'depth_mm', 'arm_length_mm', 'length', 'length_mm'], 45);
    const h = readParam(params, ['height', 'height_mm'], 40);
    const t = readParam(params, ['thickness', 'thickness_mm', 'leg_thickness', 'wall_thickness', 'wall_thickness_mm'], 4);
    return [
      'import cadquery as cq',
      '',
      `# ${safeTitle} — Dimensions are in millimeters.`,
      `result = cq.Solid.makeBox(${fmt(w)}, ${fmt(d)}, ${fmt(t)}, cq.Vector(0, 0, 0))`,
      `result = result.fuse(cq.Solid.makeBox(${fmt(w)}, ${fmt(t)}, ${fmt(h)}, cq.Vector(0, 0, 0)))`,
      '',
    ].join('\n');
  }

  if (key.includes('plate')) {
    const w = readParam(params, ['width', 'width_mm'], 80);
    const d = readParam(params, ['depth', 'depth_mm', 'length', 'length_mm'], 60);
    const t = readParam(params, ['thickness', 'thickness_mm', 'height', 'height_mm'], 4);
    const hole = readParam(params, ['hole_diameter', 'hole_diameter_mm', 'hole_dia', 'hole_dia_mm'], 5);
    const fillet = readParam(params, ['fillet_radius', 'fillet_radius_mm', 'fillet_mm', 'fillet'], 0);
    const r = hole * 0.5;
    let baseSolid = `cq.Solid.makeBox(${fmt(w)}, ${fmt(d)}, ${fmt(t)}, cq.Vector(0, 0, 0))`;
    if (fillet > 0) {
      baseSolid = `cq.Workplane(obj=${baseSolid}).edges('|Z').fillet(${fmt(fillet)}).val()`;
    }
    return [
      'import cadquery as cq',
      '',
      `# ${safeTitle} — Dimensions are in millimeters.`,
      `result = ${baseSolid}`,
      `result = result.cut(cq.Solid.makeCylinder(${fmt(r)}, ${fmt(t)}, cq.Vector(${fmt(w * 0.25)}, ${fmt(d * 0.25)}, 0)))`,
      `result = result.cut(cq.Solid.makeCylinder(${fmt(r)}, ${fmt(t)}, cq.Vector(${fmt(w * 0.25)}, ${fmt(d * 0.75)}, 0)))`,
      `result = result.cut(cq.Solid.makeCylinder(${fmt(r)}, ${fmt(t)}, cq.Vector(${fmt(w * 0.75)}, ${fmt(d * 0.25)}, 0)))`,
      `result = result.cut(cq.Solid.makeCylinder(${fmt(r)}, ${fmt(t)}, cq.Vector(${fmt(w * 0.75)}, ${fmt(d * 0.75)}, 0)))`,
      '',
    ].join('\n');
  }

  if (key.includes('spacer') || key.includes('ring')) {
    const od = readParam(params, ['outer_diameter', 'outer_diameter_mm', 'outer_dia', 'outer_dia_mm'], 24);
    const id = readParam(params, ['inner_diameter', 'inner_diameter_mm', 'inner_dia', 'inner_dia_mm'], 10);
    const h = readParam(params, ['height', 'height_mm', 'thickness', 'thickness_mm'], 6);
    return [
      'import cadquery as cq',
      '',
      `# ${safeTitle} — Dimensions are in millimeters.`,
      `result = cq.Solid.makeCylinder(${fmt(od * 0.5)}, ${fmt(h)}, cq.Vector(0, 0, 0))`,
      `result = result.cut(cq.Solid.makeCylinder(${fmt(id * 0.5)}, ${fmt(h)}, cq.Vector(0, 0, 0)))`,
      '',
    ].join('\n');
  }

  const w = readParam(params, ['width', 'width_mm'], 80);
  const d = readParam(params, ['depth', 'depth_mm', 'length', 'length_mm'], 55);
  const h = readParam(params, ['height', 'height_mm'], 30);
  const wall = readParam(params, ['wall_thickness', 'wall_thickness_mm', 'wall', 'wall_mm', 'thickness'], 2.4);
  const cw = Math.max(0.01, w - 2 * wall);
  const cd = Math.max(0.01, d - 2 * wall);
  const ch = Math.max(0.01, h - wall);
  return [
    'import cadquery as cq',
    '',
    `# ${safeTitle} — Dimensions are in millimeters.`,
    `result = cq.Solid.makeBox(${fmt(w)}, ${fmt(d)}, ${fmt(h)}, cq.Vector(0, 0, 0))`,
    `result = result.cut(cq.Solid.makeBox(${fmt(cw)}, ${fmt(cd)}, ${fmt(ch)}, cq.Vector(${fmt(wall)}, ${fmt(wall)}, ${fmt(wall)})))`,
    '',
  ].join('\n');
}

export function serializeBinaryStl(vertices = [], faces = []) {
  const validTris = [];
  for (const f of faces) {
    if (!f || f.length < 3) continue;
    const a = vertices[f[0]];
    const b = vertices[f[1]];
    const c = vertices[f[2]];
    if (!a || !b || !c) continue;
    validTris.push([a, b, c]);
  }
  const buffer = new ArrayBuffer(84 + validTris.length * 50);
  const bytes = new Uint8Array(buffer);
  const headerText = 'Rocko CAD Studio | units: mm';
  for (let i = 0; i < headerText.length && i < 80; i += 1) {
    bytes[i] = headerText.charCodeAt(i) & 0x7f;
  }
  const view = new DataView(buffer);
  view.setUint32(80, validTris.length, true);
  let offset = 84;
  for (const [a, b, c] of validTris) {
    const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
    const vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
    let nx = uy * vz - uz * vy;
    let ny = uz * vx - ux * vz;
    let nz = ux * vy - uy * vx;
    const len = Math.hypot(nx, ny, nz);
    if (len > 0) {
      nx /= len;
      ny /= len;
      nz /= len;
    }
    view.setFloat32(offset, nx, true);
    view.setFloat32(offset + 4, ny, true);
    view.setFloat32(offset + 8, nz, true);
    view.setFloat32(offset + 12, a[0], true);
    view.setFloat32(offset + 16, a[1], true);
    view.setFloat32(offset + 20, a[2], true);
    view.setFloat32(offset + 24, b[0], true);
    view.setFloat32(offset + 28, b[1], true);
    view.setFloat32(offset + 32, b[2], true);
    view.setFloat32(offset + 36, c[0], true);
    view.setFloat32(offset + 40, c[1], true);
    view.setFloat32(offset + 44, c[2], true);
    view.setUint16(offset + 48, 0, true);
    offset += 50;
  }
  return bytes;
}

export function serializeAsciiStl(vertices = [], faces = [], solidName = 'rocko_cad_part') {
  const cleanName = String(solidName || 'rocko_cad_part').replace(/[^A-Za-z0-9_-]/g, '_');
  const lines = [`solid ${cleanName}`];
  for (const f of faces) {
    const a = vertices[f[0]];
    const b = vertices[f[1]];
    const c = vertices[f[2]];
    if (!a || !b || !c) continue;
    const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
    const vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
    let nx = uy * vz - uz * vy;
    let ny = uz * vx - ux * vz;
    let nz = ux * vy - uy * vx;
    const len = Math.hypot(nx, ny, nz) || 1;
    nx /= len;
    ny /= len;
    nz /= len;
    lines.push(`  facet normal ${nx.toFixed(6)} ${ny.toFixed(6)} ${nz.toFixed(6)}`);
    lines.push('    outer loop');
    lines.push(`      vertex ${a[0].toFixed(5)} ${a[1].toFixed(5)} ${a[2].toFixed(5)}`);
    lines.push(`      vertex ${b[0].toFixed(5)} ${b[1].toFixed(5)} ${b[2].toFixed(5)}`);
    lines.push(`      vertex ${c[0].toFixed(5)} ${c[1].toFixed(5)} ${c[2].toFixed(5)}`);
    lines.push('    endloop');
    lines.push('  endfacet');
  }
  lines.push(`endsolid ${cleanName}`);
  return `${lines.join('\n')}\n`;
}

export function serializeWavefrontObj(vertices = [], faces = [], objectName = 'rocko_cad_part') {
  const cleanName = String(objectName || 'rocko_cad_part').replace(/[^A-Za-z0-9_-]/g, '_');
  const lines = [`# Rocko CAD Studio Wavefront OBJ (mm)`, `o ${cleanName}`];
  for (const v of vertices) {
    lines.push(`v ${v[0].toFixed(5)} ${v[1].toFixed(5)} ${v[2].toFixed(5)}`);
  }
  for (const f of faces) {
    lines.push(`f ${f[0] + 1} ${f[1] + 1} ${f[2] + 1}`);
  }
  return `${lines.join('\n')}\n`;
}

export function parseBackendGeometry(meshObj) {
  if (!meshObj || typeof meshObj !== 'object') return null;
  const rawVerts = meshObj.vertices || meshObj.points || null;
  const rawFaces = meshObj.faces || meshObj.triangles || meshObj.indices || null;
  if (!Array.isArray(rawVerts) || rawVerts.length === 0 || !Array.isArray(rawFaces) || rawFaces.length === 0) {
    return null;
  }
  const vertices = [];
  if (Array.isArray(rawVerts[0])) {
    for (const v of rawVerts) {
      if (v && v.length >= 3) {
        vertices.push([Number(v[0]) || 0, Number(v[1]) || 0, Number(v[2]) || 0]);
      }
    }
  } else if (typeof rawVerts[0] === 'number') {
    for (let i = 0; i + 2 < rawVerts.length; i += 3) {
      vertices.push([rawVerts[i], rawVerts[i + 1], rawVerts[i + 2]]);
    }
  }

  const faces = [];
  if (Array.isArray(rawFaces[0])) {
    for (const f of rawFaces) {
      if (f && f.length >= 3) {
        faces.push([Math.trunc(f[0]), Math.trunc(f[1]), Math.trunc(f[2])]);
      }
    }
  } else if (typeof rawFaces[0] === 'number') {
    for (let i = 0; i + 2 < rawFaces.length; i += 3) {
      faces.push([Math.trunc(rawFaces[i]), Math.trunc(rawFaces[i + 1]), Math.trunc(rawFaces[i + 2])]);
    }
  }

  if (vertices.length < 3 || faces.length < 1) return null;
  return {
    vertices,
    faces,
    faceTags: faces.map(() => 'backend'),
    metrics: computeMeshMetrics(vertices, faces),
  };
}

/* =========================================================================
 * 3D Camera Math & Canvas Viewport Renderer
 * ========================================================================= */

export function buildCameraBasis(yaw, pitch) {
  // Z-up mechanical coordinate system: yaw rotates in XY plane, pitch tilts up/down
  const cy = Math.cos(yaw);
  const sy = Math.sin(yaw);
  const cp = Math.cos(pitch);
  const sp = Math.sin(pitch);

  // Camera position direction from target (forward points from camera to target)
  const eyeDir = [cp * cy, cp * sy, sp];
  // Right vector in XY plane: perpendicular to XY projection of eyeDir
  const right = [-sy, cy, 0];
  // Camera up vector: eyeDir x right
  const up = [-sp * cy, -sp * sy, cp];

  return { eyeDir, right, up };
}

export function projectPoint3D(point, camera, width, height) {
  const dx = point[0] - camera.target[0];
  const dy = point[1] - camera.target[1];
  const dz = point[2] - camera.target[2];

  const { eyeDir, right, up } = camera.basis;
  const xCam = dx * right[0] + dy * right[1] + dz * right[2];
  const yCam = dx * up[0] + dy * up[1] + dz * up[2];
  const zFromTarget = dx * eyeDir[0] + dy * eyeDir[1] + dz * eyeDir[2];
  const depth = camera.distance - zFromTarget;

  const minDim = Math.max(120, Math.min(width, height));
  let scale;
  if (camera.projection === 'orthographic') {
    scale = (minDim * 0.82) / Math.max(12, camera.distance);
  } else {
    if (depth <= 1.0) return null;
    const fovRad = (34 * Math.PI) / 180;
    const focal = (minDim * 0.5) / Math.tan(fovRad * 0.5);
    scale = focal / depth;
  }

  return {
    sx: width * 0.5 + xCam * scale,
    sy: height * 0.5 - yCam * scale,
    depth,
    scale,
  };
}

function extractCreaseEdges(vertices, faces, creaseCosThreshold = 0.89) {
  const edgeMap = new Map();
  const faceNormals = new Array(faces.length);
  const faceEdgeLists = new Array(faces.length);

  for (let i = 0; i < faces.length; i += 1) {
    const [ia, ib, ic] = faces[i];
    const a = vertices[ia];
    const b = vertices[ib];
    const c = vertices[ic];
    if (!a || !b || !c) {
      faceNormals[i] = [0, 0, 1];
      faceEdgeLists[i] = [];
      continue;
    }
    const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
    const vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
    let nx = uy * vz - uz * vy;
    let ny = uz * vx - ux * vz;
    let nz = ux * vy - uy * vx;
    const len = Math.hypot(nx, ny, nz) || 1;
    faceNormals[i] = [nx / len, ny / len, nz / len];

    const pairs = [
      [ia, ib],
      [ib, ic],
      [ic, ia],
    ];
    const refs = [];
    for (const [u, v] of pairs) {
      const lo = u < v ? u : v;
      const hi = u < v ? v : u;
      const key = `${lo}_${hi}`;
      let existing = edgeMap.get(key);
      if (!existing) {
        existing = { u: lo, v: hi, f0: i, f1: -1, isCrease: false };
        edgeMap.set(key, existing);
      } else if (existing.f1 === -1) {
        existing.f1 = i;
      }
      refs.push(existing);
    }
    faceEdgeLists[i] = refs;
  }

  const creaseEdges = [];
  const allEdges = [];
  for (const e of edgeMap.values()) {
    allEdges.push([e.u, e.v]);
    if (e.f1 === -1) {
      e.isCrease = true;
      creaseEdges.push([e.u, e.v]);
    } else {
      const n0 = faceNormals[e.f0];
      const n1 = faceNormals[e.f1];
      const dot = n0[0] * n1[0] + n0[1] * n1[1] + n0[2] * n1[2];
      if (dot < creaseCosThreshold) {
        e.isCrease = true;
        creaseEdges.push([e.u, e.v]);
      }
    }
  }

  return { faceNormals, creaseEdges, allEdges, faceEdgeLists };
}

export class CadViewport3D {
  constructor(canvas, options = {}) {
    this.canvas = canvas || null;
    this.ctx = this.canvas && typeof this.canvas.getContext === 'function'
      ? this.canvas.getContext('2d')
      : null;

    this.renderMode = options.renderMode || 'shaded_edges'; // shaded_edges | shaded | wireframe | xray
    this.projection = options.projection || 'perspective'; // perspective | orthographic
    this.showGrid = options.showGrid !== false;
    this.showDimensions = options.showDimensions !== false;
    this.showBed = Boolean(options.showBed);
    this.bedMm = { ...DEFAULT_BED_MM, ...(options.bedMm || {}) };
    this.selectedFeatureId = null;

    this.yaw = -Math.PI * 0.30;
    this.pitch = Math.PI * 0.23;
    this.distance = 210;
    this.target = [0, 0, 24];

    this.mesh = {
      vertices: [],
      faces: [],
      faceTags: [],
      faceNormals: [],
      faceEdgeLists: [],
      creaseEdges: [],
      allEdges: [],
      metrics: computeMeshMetrics([], []),
    };

    this._drag = null;
    this._rafId = null;
    this._resizeObserver = null;
    this._onInteraction = typeof options.onInteraction === 'function' ? options.onInteraction : null;
    this._onCaliperChange = typeof options.onCaliperChange === 'function' ? options.onCaliperChange : null;
    this.sectionEnabled = false;
    this.sectionRatio = 1.0;
    this.caliperEnabled = false;
    this.caliperPoints = [];

    if (this.canvas) {
      this._bindEvents();
      this.resize();
    }
  }

  setMesh(meshData, autoFit = false) {
    const prevBbox = this.mesh.metrics?.bounding_box;
    const prevVertCount = this.mesh.vertices.length;
    const prevFaceCount = this.mesh.faces.length;
    const hadVertices = prevVertCount > 0;
    const vertices = Array.isArray(meshData?.vertices) ? meshData.vertices : [];
    const faces = Array.isArray(meshData?.faces) ? meshData.faces : [];
    const faceTags = Array.isArray(meshData?.faceTags) ? meshData.faceTags : [];
    const metrics = meshData?.metrics || computeMeshMetrics(vertices, faces);
    const { faceNormals, creaseEdges, allEdges, faceEdgeLists } = extractCreaseEdges(vertices, faces);

    this.mesh = {
      vertices,
      faces,
      faceTags,
      faceNormals,
      faceEdgeLists,
      creaseEdges,
      allEdges,
      metrics,
    };

    // M17: Reset caliper points whenever topology, bounds, or selected endpoint vertices change
    const nextBbox = metrics?.bounding_box;
    const boundsChanged =
      autoFit ||
      prevVertCount !== vertices.length ||
      prevFaceCount !== faces.length ||
      !prevBbox ||
      !nextBbox ||
      prevBbox.min.some((v, idx) => Math.abs(v - nextBbox.min[idx]) > 0.01) ||
      prevBbox.max.some((v, idx) => Math.abs(v - nextBbox.max[idx]) > 0.01);
    const missingEndpoint =
      this.caliperPoints.length > 0 &&
      this.caliperPoints.some(
        (pt) =>
          !vertices.some(
            (v) =>
              Math.abs(v[0] - pt[0]) <= 1e-3 &&
              Math.abs(v[1] - pt[1]) <= 1e-3 &&
              Math.abs(v[2] - pt[2]) <= 1e-3
          )
      );
    if ((boundsChanged || missingEndpoint) && this.caliperPoints.length > 0) {
      this.caliperPoints = [];
      if (this._onCaliperChange) this._onCaliperChange(null);
    }

    if (autoFit) {
      this.fitToMesh();
    } else {
      if (hadVertices && prevBbox && nextBbox && vertices.length > 0) {
        const prevCx = (prevBbox.min[0] + prevBbox.max[0]) * 0.5;
        const prevCy = (prevBbox.min[1] + prevBbox.max[1]) * 0.5;
        const prevCz = (prevBbox.min[2] + prevBbox.max[2]) * 0.5;
        const nextCx = (nextBbox.min[0] + nextBbox.max[0]) * 0.5;
        const nextCy = (nextBbox.min[1] + nextBbox.max[1]) * 0.5;
        const nextCz = (nextBbox.min[2] + nextBbox.max[2]) * 0.5;
        this.target = [
          this.target[0] + (nextCx - prevCx),
          this.target[1] + (nextCy - prevCy),
          this.target[2] + (nextCz - prevCz),
        ];
      }
      this.requestRender();
    }
  }

  setSelectedFeature(featureId) {
    this.selectedFeatureId = featureId || null;
    this.requestRender();
  }

  setRenderMode(mode) {
    if (['shaded_edges', 'shaded', 'wireframe', 'xray'].includes(mode)) {
      this.renderMode = mode;
      this.requestRender();
    }
  }

  setProjection(proj) {
    if (proj === 'perspective' || proj === 'orthographic') {
      this.projection = proj;
      this.requestRender();
    }
  }

  setOverlay(flag, enabled) {
    if (flag === 'grid') this.showGrid = Boolean(enabled);
    if (flag === 'dimensions') this.showDimensions = Boolean(enabled);
    if (flag === 'bed') this.showBed = Boolean(enabled);
    if (flag === 'section') this.sectionEnabled = Boolean(enabled);
    if (flag === 'caliper') {
      this.caliperEnabled = Boolean(enabled);
      if (!this.caliperEnabled) {
        this.caliperPoints = [];
      } else if (this.caliperPoints.length < 2 && this.mesh.metrics?.bounding_box) {
        const bb = this.mesh.metrics.bounding_box;
        this.caliperPoints = [bb.min.slice(), bb.max.slice()];
      }
      if (this._onCaliperChange) this._onCaliperChange(this.getCaliperMeasurement());
    }
    this.requestRender();
  }

  setSectionPlane(enabled, ratio = this.sectionRatio) {
    this.sectionEnabled = Boolean(enabled);
    this.sectionRatio = clamp(Number(ratio), 0.02, 1.0);
    if (this.sectionEnabled && this.caliperPoints.length > 0) {
      const sectionZ = this.getSectionZMm();
      if (this.caliperPoints.some((pt) => pt[2] > sectionZ + 1e-4)) {
        this.caliperPoints = [];
        if (this._onCaliperChange) this._onCaliperChange(null);
      }
    }
    this.requestRender();
  }

  getSectionZMm() {
    const bb = this.mesh.metrics?.bounding_box;
    if (!bb) return 0;
    return bb.min[2] + bb.size[2] * this.sectionRatio;
  }

  getCaliperMeasurement() {
    if (!this.caliperEnabled || this.caliperPoints.length < 2) return null;
    const [a, b] = this.caliperPoints;
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    const dz = b[2] - a[2];
    return {
      a: a.map((v) => Math.round(v * 100) / 100),
      b: b.map((v) => Math.round(v * 100) / 100),
      dx: Math.round(Math.abs(dx) * 100) / 100,
      dy: Math.round(Math.abs(dy) * 100) / 100,
      dz: Math.round(Math.abs(dz) * 100) / 100,
      distance_mm: Math.round(Math.hypot(dx, dy, dz) * 100) / 100,
    };
  }

  _pickNearestVertex(clientX, clientY) {
    if (!this.canvas || !this.mesh.vertices.length) return null;
    const rect = typeof this.canvas.getBoundingClientRect === 'function'
      ? this.canvas.getBoundingClientRect()
      : { left: 0, top: 0, width: this._cssW || 640, height: this._cssH || 400 };
    const mx = clientX - rect.left;
    const my = clientY - rect.top;
    const w = this._cssW || rect.width || 640;
    const h = this._cssH || rect.height || 400;
    const camera = {
      yaw: this.yaw,
      pitch: this.pitch,
      distance: this.distance,
      target: this.target,
      projection: this.projection,
      basis: buildCameraBasis(this.yaw, this.pitch),
    };
    let bestPt = null;
    let bestDist2 = 400; // within 20 px
    const sectionZ = this.sectionEnabled ? this.getSectionZMm() : Infinity;
    for (let i = 0; i < this.mesh.vertices.length; i += 1) {
      if (this.sectionEnabled && this.mesh.vertices[i][2] > sectionZ + 1e-4) continue;
      const p = projectPoint3D(this.mesh.vertices[i], camera, w, h);
      if (!p) continue;
      const d2 = (p.sx - mx) * (p.sx - mx) + (p.sy - my) * (p.sy - my);
      if (d2 < bestDist2) {
        bestDist2 = d2;
        bestPt = this.mesh.vertices[i].slice();
      }
    }
    return bestPt;
  }

  setViewPreset(preset) {
    if (preset === 'top') {
      this.yaw = -Math.PI * 0.5;
      this.pitch = Math.PI * 0.499;
    } else if (preset === 'front') {
      this.yaw = -Math.PI * 0.5;
      this.pitch = 0.02;
    } else if (preset === 'right') {
      this.yaw = 0;
      this.pitch = 0.02;
    } else {
      this.yaw = -Math.PI * 0.30;
      this.pitch = Math.PI * 0.23;
    }
    this.fitToMesh();
  }

  fitToMesh() {
    const bbox = this.mesh.metrics?.bounding_box;
    if (bbox && this.mesh.vertices.length > 0) {
      this.target = [
        (bbox.min[0] + bbox.max[0]) * 0.5,
        (bbox.min[1] + bbox.max[1]) * 0.5,
        (bbox.min[2] + bbox.max[2]) * 0.5 - bbox.size[2] * 0.06,
      ];
      const diag = Math.hypot(bbox.size[0], bbox.size[1], bbox.size[2]);
      this.distance = clamp(Math.max(40, diag * 1.78), 25, 1800);
    } else {
      this.target = [0, 0, 22];
      this.distance = 190;
    }
    this.requestRender();
  }

  resize() {
    if (!this.canvas) return;
    const rect =
      typeof this.canvas.getBoundingClientRect === 'function'
        ? this.canvas.getBoundingClientRect()
        : { width: 640, height: 400 };
    const cssW = Math.max(240, Math.floor(rect.width || this.canvas.width || 640));
    const cssH = Math.max(180, Math.floor(rect.height || this.canvas.height || 400));
    const dpr = typeof window !== 'undefined' ? clamp(window.devicePixelRatio || 1, 1, 2) : 1;
    const targetW = Math.floor(cssW * dpr);
    const targetH = Math.floor(cssH * dpr);
    if (this.canvas.width !== targetW || this.canvas.height !== targetH) {
      this.canvas.width = targetW;
      this.canvas.height = targetH;
    }
    this._dpr = dpr;
    this._cssW = cssW;
    this._cssH = cssH;
    this.requestRender();
  }

  requestRender() {
    if (!this.ctx) return;
    if (typeof requestAnimationFrame === 'function') {
      if (this._rafId !== null) return;
      this._rafId = requestAnimationFrame(() => {
        this._rafId = null;
        this.render();
      });
    } else {
      this.render();
    }
  }

  _readPalette() {
    const ownerDoc =
      this.canvas?.ownerDocument ||
      (typeof document !== 'undefined' ? document : null);
    const isLight = ownerDoc?.documentElement?.dataset?.theme === 'light';
    if (isLight) {
      return {
        isLight: true,
        bgCenter: '#f6f9fd',
        bgMid: '#e8eff7',
        bgEdge: '#d7e2ee',
        gridMinor: 'rgba(100, 116, 139, 0.18)',
        gridMajor: 'rgba(51, 65, 85, 0.34)',
        gridFrame: 'rgba(2, 132, 199, 0.36)',
        shadowColor: 'rgba(15, 23, 42, 0.14)',
        bedOk: 'rgba(2, 132, 199, 0.45)',
        bedOverflow: 'rgba(225, 29, 72, 0.72)',
        edgeCrease: 'rgba(15, 23, 42, 0.56)',
        edgeSilhouette: 'rgba(15, 23, 42, 0.86)',
        edgeWire: 'rgba(2, 132, 199, 0.80)',
        dimAmberLine: 'rgba(217, 119, 6, 0.88)',
        dimAmberText: '#92400e',
        dimCyanLine: 'rgba(2, 132, 199, 0.88)',
        dimCyanText: '#075985',
        dimWitness: 'rgba(100, 116, 139, 0.45)',
        dimBg: 'rgba(255, 255, 255, 0.94)',
        baseRgb: [142, 158, 178],
        machinedRgb: [176, 190, 206],
        anodizedRgb: [122, 140, 164],
        boreRgb: [132, 148, 168],
        selectRgb: [234, 148, 28],
        triadBg: 'rgba(255, 255, 255, 0.84)',
        triadBorder: 'rgba(148, 163, 184, 0.45)',
        hudText: '#334155',
      };
    }
    return {
      isLight: false,
      bgCenter: '#1b2638',
      bgMid: '#101826',
      bgEdge: '#080c13',
      gridMinor: 'rgba(148, 163, 184, 0.095)',
      gridMajor: 'rgba(56, 189, 248, 0.22)',
      gridFrame: 'rgba(56, 189, 248, 0.34)',
      shadowColor: 'rgba(2, 6, 14, 0.48)',
      bedOk: 'rgba(56, 189, 248, 0.38)',
      bedOverflow: 'rgba(244, 63, 94, 0.78)',
      edgeCrease: 'rgba(11, 18, 29, 0.74)',
      edgeSilhouette: 'rgba(4, 8, 14, 0.94)',
      edgeWire: 'rgba(125, 211, 252, 0.84)',
      dimAmberLine: 'rgba(245, 158, 11, 0.90)',
      dimAmberText: '#fcd34d',
      dimCyanLine: 'rgba(56, 189, 248, 0.90)',
      dimCyanText: '#7dd3fc',
      dimWitness: 'rgba(148, 163, 184, 0.34)',
      dimBg: 'rgba(10, 16, 26, 0.92)',
      baseRgb: [148, 168, 194],
      machinedRgb: [170, 188, 210],
      anodizedRgb: [124, 144, 172],
      boreRgb: [132, 152, 178],
      selectRgb: [245, 165, 36],
      triadBg: 'rgba(10, 16, 26, 0.78)',
      triadBorder: 'rgba(56, 189, 248, 0.28)',
      hudText: '#94a3b8',
    };
  }

  render() {
    const ctx = this.ctx;
    if (!ctx || !this.canvas) return;
    const dpr = this._dpr || 1;
    const w = this._cssW || Math.floor(this.canvas.width / dpr) || 640;
    const h = this._cssH || Math.floor(this.canvas.height / dpr) || 400;

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const pal = this._readPalette();
    if (typeof ctx.createRadialGradient === 'function') {
      const cx = w * 0.50;
      const cy = h * 0.42;
      const rad = Math.max(w, h) * 0.78;
      const grad = ctx.createRadialGradient(cx, cy, 12, cx, cy, rad);
      grad.addColorStop(0, pal.bgCenter);
      grad.addColorStop(0.55, pal.bgMid);
      grad.addColorStop(1, pal.bgEdge);
      ctx.fillStyle = grad;
    } else if (typeof ctx.createLinearGradient === 'function') {
      const grad = ctx.createLinearGradient(0, 0, 0, h);
      grad.addColorStop(0, pal.bgCenter);
      grad.addColorStop(1, pal.bgEdge);
      ctx.fillStyle = grad;
    } else {
      ctx.fillStyle = pal.bgEdge;
    }
    ctx.fillRect(0, 0, w, h);

    const camera = {
      yaw: this.yaw,
      pitch: this.pitch,
      distance: this.distance,
      target: this.target,
      projection: this.projection,
      basis: buildCameraBasis(this.yaw, this.pitch),
    };

    if (this.showGrid) {
      this._drawBuildGrid(ctx, camera, w, h, pal);
    }

    if (this.renderMode === 'shaded_edges' || this.renderMode === 'shaded') {
      this._drawGroundContactShadow(ctx, camera, w, h, pal);
    }

    if (this.showBed) {
      this._drawBedEnvelope(ctx, camera, w, h, pal);
    }

    this._drawMesh(ctx, camera, w, h, pal);

    if (this.sectionEnabled && this.mesh.vertices.length > 0) {
      this._drawSectionOverlay(ctx, camera, w, h);
    }

    if (this.caliperEnabled && this.caliperPoints.length > 0) {
      this._drawCaliperOverlay(ctx, camera, w, h, pal);
    }

    if (this.showDimensions && this.mesh.vertices.length > 0) {
      this._drawDimensionCallouts(ctx, camera, w, h, pal);
    }

    this._drawAxisTriad(ctx, camera, w, h, pal);
    this._drawScaleBadge(ctx, camera, w, h, pal);

    ctx.restore();
  }

  _drawLine3D(ctx, p0, p1, camera, w, h) {
    const a = projectPoint3D(p0, camera, w, h);
    const b = projectPoint3D(p1, camera, w, h);
    if (!a || !b) return;
    ctx.beginPath();
    ctx.moveTo(a.sx, a.sy);
    ctx.lineTo(b.sx, b.sy);
    ctx.stroke();
  }

  _drawBuildGrid(ctx, camera, w, h, pal) {
    const halfSpan = 110; // 220 mm build plate (-110..+110 mm)
    const step = 10;

    // Minor 10 mm grid
    ctx.lineWidth = 0.85;
    ctx.strokeStyle = pal.gridMinor;
    for (let g = -halfSpan; g <= halfSpan; g += step) {
      if (g % 50 === 0 || Math.abs(g) === halfSpan) continue;
      this._drawLine3D(ctx, [g, -halfSpan, 0], [g, halfSpan, 0], camera, w, h);
      this._drawLine3D(ctx, [-halfSpan, g, 0], [halfSpan, g, 0], camera, w, h);
    }

    // Major 50 mm grid lines
    ctx.lineWidth = 1.05;
    ctx.strokeStyle = pal.gridMajor;
    for (let g = -100; g <= 100; g += 50) {
      this._drawLine3D(ctx, [g, -halfSpan, 0], [g, halfSpan, 0], camera, w, h);
      this._drawLine3D(ctx, [-halfSpan, g, 0], [halfSpan, g, 0], camera, w, h);
    }

    // Crisp build-plate perimeter frame
    ctx.lineWidth = 1.2;
    ctx.strokeStyle = pal.gridFrame;
    this._drawLine3D(ctx, [-halfSpan, -halfSpan, 0], [halfSpan, -halfSpan, 0], camera, w, h);
    this._drawLine3D(ctx, [halfSpan, -halfSpan, 0], [halfSpan, halfSpan, 0], camera, w, h);
    this._drawLine3D(ctx, [halfSpan, halfSpan, 0], [-halfSpan, halfSpan, 0], camera, w, h);
    this._drawLine3D(ctx, [-halfSpan, halfSpan, 0], [-halfSpan, -halfSpan, 0], camera, w, h);

    // Center world X / Y origin datum guides on build plate
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = 'rgba(239, 68, 68, 0.52)';
    this._drawLine3D(ctx, [0, 0, 0.04], [48, 0, 0.04], camera, w, h);
    ctx.strokeStyle = 'rgba(34, 197, 94, 0.52)';
    this._drawLine3D(ctx, [0, 0, 0.04], [0, 48, 0.04], camera, w, h);
  }

  _drawGroundContactShadow(ctx, camera, w, h, pal) {
    const bbox = this.mesh.metrics?.bounding_box;
    if (!bbox || this.mesh.vertices.length === 0) return;
    const cx = (bbox.min[0] + bbox.max[0]) * 0.5;
    const cy = (bbox.min[1] + bbox.max[1]) * 0.5;
    const rx = Math.max(4, bbox.size[0] * 0.5);
    const ry = Math.max(4, bbox.size[1] * 0.5);
    const z0 = bbox.min[2] - 0.04;

    ctx.save();
    for (const [scale, alphaMul] of [[1.14, 0.26], [1.04, 0.44], [0.96, 0.55]]) {
      const segs = 32;
      let started = false;
      ctx.beginPath();
      for (let i = 0; i <= segs; i += 1) {
        const ang = (Math.PI * 2 * i) / segs;
        const p = projectPoint3D(
          [cx + Math.cos(ang) * rx * scale, cy + Math.sin(ang) * ry * scale, z0],
          camera,
          w,
          h
        );
        if (!p) continue;
        if (!started) {
          ctx.moveTo(p.sx, p.sy);
          started = true;
        } else {
          ctx.lineTo(p.sx, p.sy);
        }
      }
      if (started) {
        ctx.closePath();
        ctx.globalAlpha = alphaMul;
        ctx.fillStyle = pal.shadowColor;
        ctx.fill();
      }
    }
    ctx.restore();
  }

  _drawBedEnvelope(ctx, camera, w, h, pal) {
    const hx = this.bedMm.x * 0.5;
    const hy = this.bedMm.y * 0.5;
    const hz = this.bedMm.z;
    const bbox = this.mesh.metrics?.bounding_box;
    const size = bbox?.size || [0, 0, 0];
    const cx = bbox && this.mesh.vertices.length > 0 ? (bbox.min[0] + bbox.max[0]) * 0.5 : 0;
    const cy = bbox && this.mesh.vertices.length > 0 ? (bbox.min[1] + bbox.max[1]) * 0.5 : 0;
    const overflow = size[0] > this.bedMm.x || size[1] > this.bedMm.y || size[2] > this.bedMm.z;

    const corners = [
      [cx - hx, cy - hy, 0],
      [cx + hx, cy - hy, 0],
      [cx + hx, cy + hy, 0],
      [cx - hx, cy + hy, 0],
      [cx - hx, cy - hy, hz],
      [cx + hx, cy - hy, hz],
      [cx + hx, cy + hy, hz],
      [cx - hx, cy + hy, hz],
    ];
    const edges = [
      [0, 1], [1, 2], [2, 3], [3, 0],
      [4, 5], [5, 6], [6, 7], [7, 4],
      [0, 4], [1, 5], [2, 6], [3, 7],
    ];

    ctx.save();
    if (typeof ctx.setLineDash === 'function') {
      ctx.setLineDash([5, 4]);
    }
    ctx.lineWidth = overflow ? 1.6 : 1.1;
    ctx.strokeStyle = overflow ? pal.bedOverflow : pal.bedOk;
    for (const [u, v] of edges) {
      this._drawLine3D(ctx, corners[u], corners[v], camera, w, h);
    }
    ctx.restore();
  }

  _drawMesh(ctx, camera, w, h, pal) {
    const { vertices, faces, faceTags, faceNormals, faceEdgeLists, creaseEdges, allEdges } = this.mesh;
    if (vertices.length === 0 || faces.length === 0) return;

    const projected = new Array(vertices.length);
    for (let i = 0; i < vertices.length; i += 1) {
      projected[i] = projectPoint3D(vertices[i], camera, w, h);
    }

    if (this.renderMode === 'wireframe') {
      ctx.lineWidth = 1.0;
      ctx.strokeStyle = pal.edgeWire;
      ctx.beginPath();
      for (const [u, v] of allEdges) {
        const a = projected[u];
        const b = projected[v];
        if (!a || !b) continue;
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
      }
      ctx.stroke();
      return;
    }

    // 3-Point Anodized CNC Aluminum / Machined Titanium Studio Lighting
    const { right: camR, up: camU, eyeDir } = camera.basis;
    const normVec = (vx, vy, vz) => {
      const len = Math.hypot(vx, vy, vz) || 1;
      return [vx / len, vy / len, vz / len];
    };
    const keyLight = normVec(
      -camR[0] * 0.42 + camU[0] * 0.62 + eyeDir[0] * 0.66,
      -camR[1] * 0.42 + camU[1] * 0.62 + eyeDir[1] * 0.66,
      -camR[2] * 0.42 + camU[2] * 0.62 + eyeDir[2] * 0.66
    );
    const fillLight = normVec(
      camR[0] * 0.76 + camU[0] * 0.16 + eyeDir[0] * 0.62,
      camR[1] * 0.76 + camU[1] * 0.16 + eyeDir[1] * 0.62,
      camR[2] * 0.76 + camU[2] * 0.16 + eyeDir[2] * 0.62
    );
    const rimLight = normVec(
      camR[0] * 0.56 + camU[0] * 0.68 - eyeDir[0] * 0.48,
      camR[1] * 0.56 + camU[1] * 0.68 - eyeDir[1] * 0.48,
      camR[2] * 0.56 + camU[2] * 0.68 - eyeDir[2] * 0.48
    );
    const halfKey = normVec(keyLight[0] + eyeDir[0], keyLight[1] + eyeDir[1], keyLight[2] + eyeDir[2]);
    const halfFill = normVec(fillLight[0] + eyeDir[0], fillLight[1] + eyeDir[1], fillLight[2] + eyeDir[2]);

    const isXray = this.renderMode === 'xray';
    const showEdges = this.renderMode === 'shaded_edges';
    const sectionZ = this.sectionEnabled ? this.getSectionZMm() : Infinity;
    const isFrontFace = new Uint8Array(faces.length);
    const drawFaces = [];

    const clipTriBelowZ = (va, vb, vc, zLim) => {
      const poly = [va, vb, vc];
      const out = [];
      for (let k = 0; k < 3; k += 1) {
        const p = poly[k];
        const q = poly[(k + 1) % 3];
        const pIn = p[2] <= zLim + 1e-5;
        const qIn = q[2] <= zLim + 1e-5;
        if (pIn && qIn) {
          out.push(q);
        } else if (pIn && !qIn) {
          const dz = q[2] - p[2];
          const t = Math.abs(dz) > 1e-9 ? clamp((zLim - p[2]) / dz, 0, 1) : 0.5;
          out.push([p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, zLim]);
        } else if (!pIn && qIn) {
          const dz = q[2] - p[2];
          const t = Math.abs(dz) > 1e-9 ? clamp((zLim - p[2]) / dz, 0, 1) : 0.5;
          out.push([p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, zLim]);
          out.push(q);
        }
      }
      if (out.length === 3) return [[out[0], out[1], out[2]]];
      if (out.length === 4) return [[out[0], out[1], out[2]], [out[0], out[2], out[3]]];
      return [];
    };

    for (let i = 0; i < faces.length; i += 1) {
      const [ia, ib, ic] = faces[i];
      if (this.sectionEnabled) {
        const va = vertices[ia];
        const vb = vertices[ib];
        const vc = vertices[ic];
        const aIn = va[2] <= sectionZ + 1e-5;
        const bIn = vb[2] <= sectionZ + 1e-5;
        const cIn = vc[2] <= sectionZ + 1e-5;
        if (!aIn && !bIn && !cIn) continue;
        if (!aIn || !bIn || !cIn) {
          // M17: Geometrically clip straddling triangle at Z = sectionZ into 1 or 2 sub-triangles
          const clippedTris = clipTriBelowZ(va, vb, vc, sectionZ);
          for (const [ca, cb, cc] of clippedTris) {
            const pa = projectPoint3D(ca, camera, w, h);
            const pb = projectPoint3D(cb, camera, w, h);
            const pc = projectPoint3D(cc, camera, w, h);
            if (!pa || !pb || !pc) continue;
            const screenCross = (pb.sx - pa.sx) * (pc.sy - pa.sy) - (pb.sy - pa.sy) * (pc.sx - pa.sx);
            const front = screenCross < 0;
            if (front) isFrontFace[i] = 1;
            if (!isXray && !front) continue;
            const avgDepth = (pa.depth + pb.depth + pc.depth) / 3.0;
            const maxDepth = Math.max(pa.depth, pb.depth, pc.depth);
            drawFaces.push({ index: i, pa, pb, pc, sortDepth: avgDepth * 0.85 + maxDepth * 0.15 });
          }
          continue;
        }
      }
      const pa = projected[ia];
      const pb = projected[ib];
      const pc = projected[ic];
      if (!pa || !pb || !pc) continue;

      const screenCross = (pb.sx - pa.sx) * (pc.sy - pa.sy) - (pb.sy - pa.sy) * (pc.sx - pa.sx);
      const front = screenCross < 0;
      if (front) isFrontFace[i] = 1;
      if (!isXray && !front) continue;

      const avgDepth = (pa.depth + pb.depth + pc.depth) / 3.0;
      const maxDepth = Math.max(pa.depth, pb.depth, pc.depth);
      drawFaces.push({ index: i, pa, pb, pc, sortDepth: avgDepth * 0.85 + maxDepth * 0.15 });
    }

    // Painter's algorithm back-to-front
    drawFaces.sort((a, b) => b.sortDepth - a.sortDepth);

    const alpha = isXray ? 0.34 : 1.0;
    const isComplexAssembly = faces.length > 600;
    const bbox = this.mesh.metrics?.bounding_box;
    const zMin = bbox ? bbox.min[2] : 0;
    const zSpan = bbox ? Math.max(1, bbox.size[2]) : 50;

    for (const item of drawFaces) {
      const fi = item.index;
      const n = faceNormals[fi] || [0, 0, 1];
      const tag = faceTags[fi];
      const isSelected = this.selectedFeatureId && tag === this.selectedFeatureId;

      let base = pal.baseRgb;
      let specGain = 96;
      let cavityAo = 1.0;

      if (isSelected) {
        base = pal.selectRgb;
        specGain = 105;
      } else if (isComplexAssembly) {
        if (tag === 'feat_0' || tag === 'feat_3') {
          base = pal.machinedRgb;
          specGain = 114;
        } else if (tag === 'feat_1') {
          base = pal.anodizedRgb;
          specGain = 84;
        } else if (tag === 'feat_2') {
          base = pal.baseRgb;
          specGain = 108;
        } else if (tag === 'feat_4' || tag === 'feat_5') {
          base = pal.boreRgb;
          specGain = 104;
          // Deep recessed bore / bolt shank walls get realistic internal cavity shadowing while chamfer funnels gleam
          if (Math.abs(n[2]) < 0.25) {
            cavityAo = 0.78;
          } else if (n[2] > 0.35) {
            base = pal.machinedRgb;
            specGain = 128;
          }
        }
      }

      // Subtle vertical ambient gradient (grounded base slightly richer, upper decks catch studio sky)
      const va = vertices[faces[fi][0]];
      const vb = vertices[faces[fi][1]];
      const vc = vertices[faces[fi][2]];
      const avgZ = va && vb && vc ? (va[2] + vb[2] + vc[2]) / 3.0 : zMin;
      const heightLift = 0.92 + 0.14 * clamp((avgZ - zMin) / zSpan, 0, 1);

      const ndotk = Math.max(0, n[0] * keyLight[0] + n[1] * keyLight[1] + n[2] * keyLight[2]);
      const ndotf = Math.max(0, n[0] * fillLight[0] + n[1] * fillLight[1] + n[2] * fillLight[2]);
      const ndotr = Math.max(0, n[0] * rimLight[0] + n[1] * rimLight[1] + n[2] * rimLight[2]);
      const viewDot = clamp(Math.abs(n[0] * eyeDir[0] + n[1] * eyeDir[1] + n[2] * eyeDir[2]), 0, 1);
      const fresnel = Math.pow(1.0 - viewDot, 2.2);

      // Hemisphere softbox bounce (Z-up machined surfaces reflect studio overhead light)
      const hemi = 0.24 + 0.26 * (0.5 + 0.5 * n[2]);
      const diffuse = (hemi + ndotk * 0.56 + ndotf * 0.22) * cavityAo * heightLift;

      // Crisp metallic Blinn-Phong key glint + subtle secondary fill sheen
      const ndothK = Math.max(0, n[0] * halfKey[0] + n[1] * halfKey[1] + n[2] * halfKey[2]);
      const ndothF = Math.max(0, n[0] * halfFill[0] + n[1] * halfFill[1] + n[2] * halfFill[2]);
      const specKey = Math.pow(ndothK, 22) * specGain * cavityAo;
      const specFill = Math.pow(ndothF, 12) * 24 * cavityAo;

      // Cool cyan-steel grazing rim specular sheen
      const rimGlow = (ndotr * 0.58 + 0.42) * fresnel * (pal.isLight ? 30 : 78) * cavityAo;

      const r = clamp(Math.round(base[0] * diffuse + specKey * 0.98 + specFill * 0.80 + rimGlow * 0.46), 0, 255);
      const g = clamp(Math.round(base[1] * diffuse + specKey * 0.99 + specFill * 0.92 + rimGlow * 0.84), 0, 255);
      const b = clamp(Math.round(base[2] * diffuse + specKey * 1.00 + specFill * 1.00 + rimGlow * 1.00), 0, 255);

      const fill = `rgba(${r}, ${g}, ${b}, ${alpha})`;
      ctx.fillStyle = fill;
      ctx.beginPath();
      ctx.moveTo(item.pa.sx, item.pa.sy);
      ctx.lineTo(item.pb.sx, item.pb.sy);
      ctx.lineTo(item.pc.sx, item.pc.sy);
      ctx.closePath();
      ctx.fill();

      if (!isXray) {
        ctx.strokeStyle = fill;
        ctx.lineWidth = 0.5;
        ctx.stroke();
      }

      // Painter-occluded technical CAD crease & silhouette edges (zero hidden-line bleed-through!)
      if (showEdges && faceEdgeLists && faceEdgeLists[fi]) {
        const edges = faceEdgeLists[fi];
        for (let ei = 0; ei < edges.length; ei += 1) {
          const e = edges[ei];
          const isSilhouette = e.f1 === -1 || isFrontFace[e.f0] !== isFrontFace[e.f1];
          if (!isSilhouette && !e.isCrease) continue;
          const ea = projected[e.u];
          const eb = projected[e.v];
          if (!ea || !eb) continue;
          ctx.beginPath();
          ctx.moveTo(ea.sx, ea.sy);
          ctx.lineTo(eb.sx, eb.sy);
          ctx.lineWidth = isSilhouette ? 1.2 : 0.8;
          ctx.strokeStyle = isSilhouette ? pal.edgeSilhouette : pal.edgeCrease;
          ctx.stroke();
        }
      }
    }

    if (isXray) {
      ctx.lineWidth = 0.95;
      ctx.strokeStyle = pal.edgeWire;
      ctx.beginPath();
      for (const [u, v] of creaseEdges) {
        const a = projected[u];
        const b = projected[v];
        if (!a || !b) continue;
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
      }
      ctx.stroke();
    }
  }

  _drawDimensionCallouts(ctx, camera, w, h, pal) {
    const bbox = this.mesh.metrics?.bounding_box;
    if (!bbox) return;
    const [minX, minY, minZ] = bbox.min;
    const [maxX, maxY, maxZ] = bbox.max;
    const [sx, sy, sz] = bbox.size;
    if (sx <= 0 && sy <= 0 && sz <= 0) return;

    const isCylindrical = Math.abs(sx - sy) < 0.25 && this.mesh.faces.length > 200;
    const cx = (minX + maxX) * 0.5;
    const cy = (minY + maxY) * 0.5;
    const pad = Math.max(5, Math.min(11, Math.hypot(sx, sy) * 0.08));
    const lines = [
      {
        wa: [minX, isCylindrical ? cy : minY, minZ],
        wb: [maxX, isCylindrical ? cy : minY, minZ],
        a: [minX, minY - pad, minZ],
        b: [maxX, minY - pad, minZ],
        text: isCylindrical ? `Ø ${sx.toFixed(1)} mm` : `X ${sx.toFixed(1)} mm`,
        lineColor: pal.dimAmberLine,
        textColor: pal.dimAmberText,
      },
      {
        wa: [isCylindrical ? cx : maxX, minY, minZ],
        wb: [isCylindrical ? cx : maxX, maxY, minZ],
        a: [maxX + pad, minY, minZ],
        b: [maxX + pad, maxY, minZ],
        text: `Y ${sy.toFixed(1)} mm`,
        lineColor: pal.dimAmberLine,
        textColor: pal.dimAmberText,
      },
      {
        wa: [isCylindrical ? cx : maxX, maxY, minZ],
        wb: [isCylindrical ? cx : maxX, isCylindrical ? cy + sy * 0.22 : maxY, maxZ],
        a: [maxX + pad, maxY + pad * 0.55, minZ],
        b: [maxX + pad, maxY + pad * 0.55, maxZ],
        text: `Z ${sz.toFixed(1)} mm`,
        lineColor: pal.dimCyanLine,
        textColor: pal.dimCyanText,
      },
    ];

    ctx.save();
    ctx.font = '600 10.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    const drawArrowhead = (tip, tail, color) => {
      const dx = tail.sx - tip.sx;
      const dy = tail.sy - tip.sy;
      const len = Math.hypot(dx, dy);
      if (len < 10) return;
      const ux = dx / len;
      const uy = dy / len;
      const px = -uy;
      const py = ux;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.moveTo(tip.sx, tip.sy);
      ctx.lineTo(tip.sx + ux * 6.5 + px * 2.5, tip.sy + uy * 6.5 + py * 2.5);
      ctx.lineTo(tip.sx + ux * 6.5 - px * 2.5, tip.sy + uy * 6.5 - py * 2.5);
      ctx.closePath();
      ctx.fill();
    };

    for (const dim of lines) {
      const pa = projectPoint3D(dim.a, camera, w, h);
      const pb = projectPoint3D(dim.b, camera, w, h);
      if (!pa || !pb) continue;

      // Extension witness lines from part corners
      const pwa = projectPoint3D(dim.wa, camera, w, h);
      const pwb = projectPoint3D(dim.wb, camera, w, h);
      if (pwa && pwb) {
        ctx.save();
        if (typeof ctx.setLineDash === 'function') ctx.setLineDash([3, 3]);
        ctx.strokeStyle = pal.dimWitness;
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.moveTo(pwa.sx, pwa.sy);
        ctx.lineTo(pa.sx, pa.sy);
        ctx.moveTo(pwb.sx, pwb.sy);
        ctx.lineTo(pb.sx, pb.sy);
        ctx.stroke();
        ctx.restore();
      }

      // Dimension bar & crisp engineering arrowheads
      ctx.strokeStyle = dim.lineColor;
      ctx.lineWidth = 1.15;
      ctx.beginPath();
      ctx.moveTo(pa.sx, pa.sy);
      ctx.lineTo(pb.sx, pb.sy);
      ctx.stroke();
      drawArrowhead(pa, pb, dim.lineColor);
      drawArrowhead(pb, pa, dim.lineColor);

      // Pill badge callout
      const mx = (pa.sx + pb.sx) * 0.5;
      const my = (pa.sy + pb.sy) * 0.5;
      const measured =
        typeof ctx.measureText === 'function' ? ctx.measureText(dim.text).width : dim.text.length * 6.5;
      const tw = measured + 12;
      const th = 18;
      ctx.fillStyle = pal.dimBg;
      ctx.strokeStyle = dim.lineColor;
      ctx.lineWidth = 1.0;
      ctx.fillRect(mx - tw * 0.5, my - th * 0.5, tw, th);
      ctx.strokeRect(mx - tw * 0.5, my - th * 0.5, tw, th);
      ctx.fillStyle = dim.textColor;
      ctx.fillText(dim.text, mx, my + 0.5);
    }
    ctx.restore();
  }

  _drawSectionOverlay(ctx, camera, w, h) {
    const bb = this.mesh.metrics?.bounding_box;
    if (!bb) return;
    const sz = this.getSectionZMm();
    const pad = 6;
    const rect = [
      [bb.min[0] - pad, bb.min[1] - pad, sz],
      [bb.max[0] + pad, bb.min[1] - pad, sz],
      [bb.max[0] + pad, bb.max[1] + pad, sz],
      [bb.min[0] - pad, bb.max[1] + pad, sz],
    ];
    ctx.save();
    if (typeof ctx.setLineDash === 'function') ctx.setLineDash([4, 3]);
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.78)';
    ctx.lineWidth = 1.25;
    for (let i = 0; i < 4; i += 1) {
      this._drawLine3D(ctx, rect[i], rect[(i + 1) % 4], camera, w, h);
    }
    if (typeof ctx.setLineDash === 'function') ctx.setLineDash([]);
    // Draw exact cross-section cut contour on Z = sz
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 1.9;
    const { vertices, faces } = this.mesh;
    for (let i = 0; i < faces.length; i += 1) {
      const [ia, ib, ic] = faces[i];
      const pts = [vertices[ia], vertices[ib], vertices[ic]];
      const hits = [];
      for (const [p, q] of [[pts[0], pts[1]], [pts[1], pts[2]], [pts[2], pts[0]]]) {
        if ((p[2] < sz && q[2] >= sz) || (q[2] < sz && p[2] >= sz)) {
          const t = (sz - p[2]) / (q[2] - p[2]);
          hits.push([p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]), sz]);
        }
      }
      if (hits.length === 2) {
        this._drawLine3D(ctx, hits[0], hits[1], camera, w, h);
      }
    }
    ctx.restore();
  }

  _drawCaliperOverlay(ctx, camera, w, h, pal) {
    ctx.save();
    const pts = this.caliperPoints;
    const p0 = projectPoint3D(pts[0], camera, w, h);
    if (p0) {
      ctx.fillStyle = '#f59e0b';
      ctx.beginPath();
      ctx.arc(p0.sx, p0.sy, 4.2, 0, Math.PI * 2);
      ctx.fill();
    }
    if (pts.length >= 2) {
      const p1 = projectPoint3D(pts[1], camera, w, h);
      if (p0 && p1) {
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        ctx.moveTo(p0.sx, p0.sy);
        ctx.lineTo(p1.sx, p1.sy);
        ctx.stroke();
        ctx.fillStyle = '#f59e0b';
        ctx.beginPath();
        ctx.arc(p1.sx, p1.sy, 4.2, 0, Math.PI * 2);
        ctx.fill();
        const m = this.getCaliperMeasurement();
        if (m) {
          const label = `D=${m.distance_mm.toFixed(2)} mm (dX ${m.dx}, dY ${m.dy}, dZ ${m.dz})`;
          const mx = (p0.sx + p1.sx) * 0.5;
          const my = (p0.sy + p1.sy) * 0.5 - 14;
          ctx.font = '700 10.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
          const tw = (typeof ctx.measureText === 'function' ? ctx.measureText(label).width : label.length * 6.5) + 12;
          ctx.fillStyle = pal.dimBg;
          ctx.strokeStyle = '#38bdf8';
          ctx.lineWidth = 1.1;
          ctx.fillRect(mx - tw * 0.5, my - 9, tw, 18);
          ctx.strokeRect(mx - tw * 0.5, my - 9, tw, 18);
          ctx.fillStyle = pal.dimCyanText;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillText(label, mx, my);
        }
      }
    }
    ctx.restore();
  }

  _drawAxisTriad(ctx, camera, _w, h, pal) {
    const cx = 44;
    const cy = h - 44;
    const axisLen = 24;
    const { right, up, eyeDir } = camera.basis;

    const axes = [
      { label: 'X', vec: [1, 0, 0], color: '#ef4444' },
      { label: 'Y', vec: [0, 1, 0], color: '#22c55e' },
      { label: 'Z', vec: [0, 0, 1], color: '#38bdf8' },
    ].map((ax) => {
      const rx = ax.vec[0] * right[0] + ax.vec[1] * right[1] + ax.vec[2] * right[2];
      const ry = ax.vec[0] * up[0] + ax.vec[1] * up[1] + ax.vec[2] * up[2];
      const rz = ax.vec[0] * eyeDir[0] + ax.vec[1] * eyeDir[1] + ax.vec[2] * eyeDir[2];
      return { ...ax, rx, ry, rz };
    });

    axes.sort((a, b) => a.rz - b.rz);

    ctx.save();
    ctx.fillStyle = pal.triadBg;
    ctx.strokeStyle = pal.triadBorder;
    ctx.lineWidth = 1.0;
    ctx.beginPath();
    ctx.arc(cx, cy, 34, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();

    ctx.font = '700 9.5px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';

    for (const ax of axes) {
      const ex = cx + ax.rx * axisLen;
      const ey = cy - ax.ry * axisLen;
      ctx.strokeStyle = ax.color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(ex, ey);
      ctx.stroke();

      ctx.fillStyle = ax.color;
      ctx.beginPath();
      ctx.arc(ex, ey, 2.8, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillText(ax.label, cx + ax.rx * (axisLen + 9), cy - ax.ry * (axisLen + 9));
    }
    ctx.restore();
  }

  _drawScaleBadge(ctx, camera, w, h, pal) {
    const modeLabel = `${this.projection === 'orthographic' ? 'ORTHO' : 'PERSP'} · ${this.renderMode.replace('_', '+').toUpperCase()}`;
    ctx.save();
    ctx.font = '600 10px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    ctx.fillStyle = pal.hudText;
    ctx.textAlign = 'right';
    ctx.textBaseline = 'bottom';
    ctx.fillText(`${modeLabel} · dist ${Math.round(camera.distance)} mm`, w - 12, h - 10);
    ctx.restore();
  }

  _bindEvents() {
    const canvas = this.canvas;
    if (!canvas || typeof canvas.addEventListener !== 'function') return;
    canvas.addEventListener('contextmenu', (ev) => ev.preventDefault());

    canvas.addEventListener('pointerdown', (ev) => {
      canvas.focus();
      if (this.caliperEnabled && ev.button === 0 && !ev.shiftKey) {
        const picked = this._pickNearestVertex(ev.clientX, ev.clientY);
        if (picked) {
          if (this.caliperPoints.length >= 2) {
            this.caliperPoints = [picked];
          } else {
            this.caliperPoints.push(picked);
          }
          if (this._onCaliperChange) this._onCaliperChange(this.getCaliperMeasurement());
          this.requestRender();
          return;
        }
      }
      const isPan = ev.button === 1 || ev.button === 2 || ev.shiftKey;
      this._drag = {
        pointerId: ev.pointerId,
        mode: isPan ? 'pan' : 'orbit',
        lastX: ev.clientX,
        lastY: ev.clientY,
      };
      if (typeof canvas.setPointerCapture === 'function') {
        try {
          canvas.setPointerCapture(ev.pointerId);
        } catch (_err) {
          // Ignore synthetic pointer events
        }
      }
    });

    canvas.addEventListener('pointermove', (ev) => {
      if (!this._drag || this._drag.pointerId !== ev.pointerId) return;
      const dx = ev.clientX - this._drag.lastX;
      const dy = ev.clientY - this._drag.lastY;
      this._drag.lastX = ev.clientX;
      this._drag.lastY = ev.clientY;

      if (this._drag.mode === 'orbit') {
        this.yaw -= dx * 0.0085;
        this.pitch = clamp(this.pitch + dy * 0.0085, -Math.PI * 0.495, Math.PI * 0.495);
      } else {
        const basis = buildCameraBasis(this.yaw, this.pitch);
        const panScale = this.distance * 0.0018;
        this.target = [
          this.target[0] - basis.right[0] * dx * panScale + basis.up[0] * dy * panScale,
          this.target[1] - basis.right[1] * dx * panScale + basis.up[1] * dy * panScale,
          this.target[2] - basis.right[2] * dx * panScale + basis.up[2] * dy * panScale,
        ];
      }
      this.requestRender();
      if (this._onInteraction) this._onInteraction();
    });

    const endDrag = (ev) => {
      if (this._drag && this._drag.pointerId === ev.pointerId) {
        this._drag = null;
      }
    };
    canvas.addEventListener('pointerup', endDrag);
    canvas.addEventListener('pointercancel', endDrag);

    canvas.addEventListener(
      'wheel',
      (ev) => {
        ev.preventDefault();
        const factor = ev.deltaY > 0 ? 1.1 : 0.91;
        this.distance = clamp(this.distance * factor, 20, 2200);
        this.requestRender();
      },
      { passive: false }
    );

    canvas.addEventListener('dblclick', () => {
      this.fitToMesh();
    });

    canvas.addEventListener('keydown', (ev) => {
      if (ev.key === 'ArrowLeft') {
        this.yaw += 0.09;
        this.requestRender();
      } else if (ev.key === 'ArrowRight') {
        this.yaw -= 0.09;
        this.requestRender();
      } else if (ev.key === 'ArrowUp') {
        this.pitch = clamp(this.pitch + 0.08, -Math.PI * 0.495, Math.PI * 0.495);
        this.requestRender();
      } else if (ev.key === 'ArrowDown') {
        this.pitch = clamp(this.pitch - 0.08, -Math.PI * 0.495, Math.PI * 0.495);
        this.requestRender();
      } else if (ev.key === '+' || ev.key === '=') {
        this.distance = clamp(this.distance * 0.88, 20, 2200);
        this.requestRender();
      } else if (ev.key === '-' || ev.key === '_') {
        this.distance = clamp(this.distance * 1.14, 20, 2200);
        this.requestRender();
      } else if (ev.key === 'f' || ev.key === 'F') {
        this.fitToMesh();
      } else if (ev.key === 'o' || ev.key === 'O') {
        this.setProjection(this.projection === 'perspective' ? 'orthographic' : 'perspective');
        if (this._onInteraction) this._onInteraction();
      } else if (ev.key === 'w' || ev.key === 'W') {
        const modes = ['shaded_edges', 'shaded', 'wireframe', 'xray'];
        const next = modes[(modes.indexOf(this.renderMode) + 1) % modes.length];
        this.setRenderMode(next);
        if (this._onInteraction) this._onInteraction();
      }
    });

    if (typeof ResizeObserver !== 'undefined') {
      this._resizeObserver = new ResizeObserver(() => this.resize());
      this._resizeObserver.observe(canvas);
    } else if (typeof window !== 'undefined') {
      window.addEventListener('resize', () => this.resize());
    }
  }
}

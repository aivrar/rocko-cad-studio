/**
 * rocko-app-bridge v1 client for Rocko CAD Studio.
 * Safe for sandboxed Canvas iframes with opaque origin ("null") and strict CSP.
 */

export const APP_ID = 'rocko-cad-studio';
export const BRIDGE_PROTOCOL = 'rocko-app-bridge';
export const BRIDGE_VERSION = 1;
export const MAX_BRIDGE_BYTES = 256 * 1024; // 256 KiB UTF-8
export const REQUEST_ID_PATTERN = /^[A-Za-z0-9._-]{1,64}$/;
export const REVISION_CONFLICT_CODE = 'apps.revision_conflict';
export const FILE_CONFLICT_CODE = 'file.conflict';
export const SCRIPT_CONFLICT_CODE = 'script.conflict';

const DEFAULT_INVOKE_TIMEOUT_MS = 60000;
const textEncoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;

function parseNumericStatus(...candidates) {
  for (const val of candidates) {
    if (typeof val === 'number' && Number.isFinite(val)) {
      return Math.trunc(val);
    }
    if (typeof val === 'string' && /^\d{3}$/.test(val.trim())) {
      return Number.parseInt(val.trim(), 10);
    }
  }
  return null;
}

export class BridgeError extends Error {
  constructor(message, code = 'bridge.error', details = null, status = null) {
    super(message || code || 'Bridge error');
    this.name = 'BridgeError';
    this.code = String(code || 'bridge.error');
    this.details = details;
    this.status = parseNumericStatus(
      status,
      details && typeof details === 'object' ? details.status : null
    );
    this.currentRevision =
      details && typeof details === 'object' && details.current_revision !== undefined
        ? details.current_revision
        : (details && typeof details === 'object' && details.revision !== undefined
          ? details.revision
          : null);
    this.currentSha256 =
      details && typeof details === 'object' && typeof details.current_sha256 === 'string'
        ? details.current_sha256
        : (details && typeof details === 'object' && typeof details.script_sha256 === 'string'
          ? details.script_sha256
          : null);
    this.diffPreview =
      details && typeof details === 'object' && typeof details.diff_preview === 'string'
        ? details.diff_preview
        : (details && typeof details === 'object' && typeof details.diff === 'string'
          ? details.diff
          : null);
    this.isFileConflict =
      this.code === FILE_CONFLICT_CODE ||
      this.code === SCRIPT_CONFLICT_CODE ||
      /file[._-]?conflict|script[._-]?conflict|sha256[._-]?conflict|hash[._-]?conflict/i.test(this.code) ||
      (this.currentSha256 !== null && (this.status === 409 || /conflict|409|sha256/i.test(this.code))) ||
      (this.status === 409 && /sha256|script|hash/i.test(this.message));
    this.isRevisionConflict =
      this.code === REVISION_CONFLICT_CODE ||
      /revision[._-]?conflict|stale[._-]?revision/i.test(this.code) ||
      (this.status === 409 && !this.isFileConflict);
    this.isConflict = this.status === 409 || this.isRevisionConflict || this.isFileConflict;
  }
}

export function isValidRequestId(id) {
  return typeof id === 'string' && REQUEST_ID_PATTERN.test(id);
}

export function utf8ByteLength(text) {
  const str = String(text ?? '');
  if (textEncoder) {
    return textEncoder.encode(str).length;
  }
  let bytes = 0;
  for (let i = 0; i < str.length; i += 1) {
    const code = str.charCodeAt(i);
    if (code <= 0x7f) {
      bytes += 1;
    } else if (code <= 0x7ff) {
      bytes += 2;
    } else if (code >= 0xd800 && code <= 0xdbff) {
      bytes += 4;
      i += 1;
    } else {
      bytes += 3;
    }
  }
  return bytes;
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function buildErrorDetails(errObj, container) {
  const base = errObj.details ?? container.details ?? null;
  const merged = isPlainObject(base) ? { ...base } : (base !== null ? { raw_details: base } : {});
  let hasExtra = isPlainObject(base) || base !== null;

  const status = parseNumericStatus(errObj.status, container.status, merged.status);
  if (status !== null) {
    merged.status = status;
    hasExtra = true;
  }

  const rev =
    errObj.current_revision !== undefined
      ? errObj.current_revision
      : (container.current_revision !== undefined
        ? container.current_revision
        : (errObj.revision !== undefined ? errObj.revision : container.revision));
  if (rev !== undefined) {
    merged.current_revision = rev;
    hasExtra = true;
  }

  const sha =
    typeof errObj.current_sha256 === 'string'
      ? errObj.current_sha256
      : (typeof container.current_sha256 === 'string'
        ? container.current_sha256
        : (typeof errObj.script_sha256 === 'string'
          ? errObj.script_sha256
          : (typeof container.script_sha256 === 'string' ? container.script_sha256 : undefined)));
  if (sha !== undefined) {
    merged.current_sha256 = sha;
    hasExtra = true;
  }

  const diff =
    typeof errObj.diff_preview === 'string'
      ? errObj.diff_preview
      : (typeof container.diff_preview === 'string'
        ? container.diff_preview
        : (typeof errObj.diff === 'string' ? errObj.diff : container.diff));
  if (typeof diff === 'string') {
    merged.diff_preview = diff;
    hasExtra = true;
  }

  return hasExtra ? merged : null;
}

function throwFromFailureObject(container, fallbackCode = 'tool.error') {
  const errObj = isPlainObject(container.error) ? container.error : {};
  const status = parseNumericStatus(errObj.status, container.status);
  let inferredCode = errObj.code || container.code || null;
  if (!inferredCode && status === 409) {
    const rawMsg = typeof container.error === 'string' ? container.error : (container.message || '');
    inferredCode = /sha256|script|hash/i.test(rawMsg) ? SCRIPT_CONFLICT_CODE : REVISION_CONFLICT_CODE;
  }
  const code = inferredCode || (status !== null ? `http.${status}` : fallbackCode);
  const message =
    errObj.message ||
    (typeof container.error === 'string' ? container.error : null) ||
    container.message ||
    code;
  const details = buildErrorDetails(errObj, container);
  throw new BridgeError(message, code, details, status);
}

/**
 * Unwraps either a flat tool response `{ ok, revision, part, ... }` or `{ ok, result }`.
 * Throws BridgeError with numeric `status` when `ok === false`.
 */
export function unwrapResponse(raw) {
  if (!isPlainObject(raw)) {
    return raw;
  }
  if (raw.ok === false) {
    throwFromFailureObject(raw, 'tool.error');
  }
  if (isPlainObject(raw.result)) {
    const inner = raw.result;
    if (inner.ok === false) {
      throwFromFailureObject(inner, 'tool.error');
    }
    return inner;
  }
  return raw;
}

function extractNonce(msg) {
  if (typeof msg.session_nonce === 'string' && msg.session_nonce.length > 0) {
    return msg.session_nonce;
  }
  if (
    isPlainObject(msg.payload) &&
    typeof msg.payload.session_nonce === 'string' &&
    msg.payload.session_nonce.length > 0
  ) {
    return msg.payload.session_nonce;
  }
  return null;
}

function applyHostHints(msg, docOverride = null) {
  const doc = docOverride || (typeof document !== 'undefined' ? document : null);
  if (!doc || !doc.documentElement) return;
  const payload = isPlainObject(msg.payload) ? msg.payload : msg;
  const theme = payload.theme || msg.theme;
  if (typeof theme === 'string' && theme.length > 0) {
    if (doc.documentElement.dataset) {
      doc.documentElement.dataset.theme = theme;
    }
  }
  if (!doc.body) return;
  const mode = payload.mode || payload.viewport_mode || msg.mode;
  if (typeof mode === 'string' && mode.length > 0) {
    if (doc.body.dataset) {
      doc.body.dataset.mode = mode;
    }
    return;
  }
  const viewport = isPlainObject(payload.viewport)
    ? payload.viewport
    : isPlainObject(msg.viewport)
      ? msg.viewport
      : null;
  if (viewport && doc.body.dataset) {
    const { width, height } = viewport;
    if (typeof width === 'number' && width < 820) {
      doc.body.dataset.mode = 'compact';
    } else if (typeof height === 'number' && height < 580) {
      doc.body.dataset.mode = 'short';
    } else {
      doc.body.dataset.mode = 'regular';
    }
  }
}

/**
 * Connects to the Agent Rocko Canvas host over postMessage (`rocko-app-bridge` v1).
 */
export function connect(appId = APP_ID, handlers = {}, env = {}) {
  const win = (env && env.window) || (typeof window !== 'undefined' ? window : null);
  const doc =
    (env && env.document) ||
    (win && win.document) ||
    (typeof document !== 'undefined' ? document : null);
  const safeAppId = typeof appId === 'string' && appId.trim() ? appId.trim() : APP_ID;
  const pending = new Map();
  const invokeQueue = [];
  let sessionNonce = null;
  let ready = false;
  let closed = false;
  let reqSeq = 0;

  function makeTimeoutError(job) {
    return new BridgeError(
      `Timed out waiting for host response to "${job.envelope.tool}".`,
      'bridge.timeout',
      { tool: job.envelope.tool, request_id: job.requestId, status: 504 },
      504
    );
  }

  function clearJobTimer(job) {
    if (!job) return;
    job.timerToken = null;
    if (job.timer !== null) {
      clearTimeout(job.timer);
      job.timer = null;
    }
  }

  function timeoutJob(job) {
    if (closed || job.settled) return;
    job.settled = true;
    clearJobTimer(job);
    const queueIndex = invokeQueue.indexOf(job);
    if (queueIndex !== -1) {
      invokeQueue.splice(queueIndex, 1);
    }
    const wasPending = pending.delete(job.requestId);
    job.reject(makeTimeoutError(job));
    if (wasPending) {
      drainQueue();
    }
  }

  function pruneExpiredQueued(now = Date.now()) {
    let i = 0;
    while (i < invokeQueue.length) {
      const queued = invokeQueue[i];
      if (queued.settled) {
        invokeQueue.splice(i, 1);
        continue;
      }
      if (queued.deadline <= now) {
        invokeQueue.splice(i, 1);
        clearJobTimer(queued);
        queued.settled = true;
        queued.reject(makeTimeoutError(queued));
        continue;
      }
      i += 1;
    }
  }

  const MAX_IN_FLIGHT = 4;

  function drainQueue(nowOverride) {
    if (closed) return;
    let firstPass = true;
    pruneExpiredQueued(typeof nowOverride === 'number' ? nowOverride : Date.now());
    while (!closed && ready && pending.size < MAX_IN_FLIGHT && invokeQueue.length > 0) {
      const job = invokeQueue.shift();
      if (job.settled) continue;
      clearJobTimer(job);
      const now = firstPass && typeof nowOverride === 'number' ? nowOverride : Date.now();
      firstPass = false;
      const remainingMs = job.deadline - now;
      if (remainingMs <= 0) {
        job.settled = true;
        job.reject(makeTimeoutError(job));
        continue;
      }
      if (sessionNonce !== null) {
        job.envelope.session_nonce = sessionNonce;
      }
      const token = {};
      job.timerToken = token;
      const timer = setTimeout(() => {
        if (job.timerToken !== token) return;
        timeoutJob(job);
      }, remainingMs);
      job.timer = timer;

      pending.set(job.requestId, {
        job,
        resolve: job.resolve,
        reject: job.reject,
        timer,
        tool: job.envelope.tool,
      });
      try {
        postToParent(job.envelope);
      } catch (err) {
        pending.delete(job.requestId);
        clearJobTimer(job);
        if (!job.settled) {
          job.settled = true;
          job.reject(
            err instanceof BridgeError
              ? err
              : new BridgeError(err?.message || 'postMessage failed', 'bridge.post_failed')
          );
        }
        continue;
      }
    }
  }

  function makeRequestId(prefix = 'req') {
    reqSeq += 1;
    const cleanPrefix =
      String(prefix || 'req')
        .replace(/[^A-Za-z0-9._-]/g, '')
        .slice(0, 12) || 'req';
    const ts = Date.now().toString(36);
    const seq = reqSeq.toString(36);
    const rand = Math.floor(Math.random() * 0xffffff).toString(36);
    const candidate = `${cleanPrefix}_${ts}_${seq}_${rand}`.slice(0, 64);
    return isValidRequestId(candidate) ? candidate : `req_${reqSeq}`;
  }

  function postToParent(message) {
    const target = win ? win.parent : null;
    if (!target || typeof target.postMessage !== 'function') {
      throw new BridgeError('Parent window bridge is unavailable.', 'bridge.no_parent');
    }
    const serialized = JSON.stringify(message);
    const byteLen = utf8ByteLength(serialized);
    if (byteLen > MAX_BRIDGE_BYTES) {
      throw new BridgeError(
        `Bridge payload (${Math.ceil(byteLen / 1024)} KiB) exceeds the 256 KiB UTF-8 limit.`,
        'bridge.payload_too_large',
        { byte_length: byteLen, max_bytes: MAX_BRIDGE_BYTES, status: 413 },
        413
      );
    }
    target.postMessage(message, '*');
  }

  function resolvePending(requestId, value) {
    const entry = pending.get(requestId);
    if (!entry) return;
    pending.delete(requestId);
    clearJobTimer(entry.job);
    if (entry.job) {
      entry.job.settled = true;
    }
    entry.resolve(value);
    drainQueue();
  }

  function rejectPending(requestId, err) {
    const entry = pending.get(requestId);
    if (!entry) return;
    pending.delete(requestId);
    clearJobTimer(entry.job);
    if (entry.job) {
      entry.job.settled = true;
    }
    entry.reject(err);
    drainQueue();
  }

  function onMessage(event) {
    if (closed) return;
    if (!win || event.source !== win.parent) {
      return;
    }
    const msg = event.data;
    if (!isPlainObject(msg)) return;
    if (msg.protocol !== BRIDGE_PROTOCOL || msg.version !== BRIDGE_VERSION) return;
    if (msg.app_id !== safeAppId) return;
    if (typeof msg.type !== 'string' || !msg.type.startsWith('host.')) return;

    const incomingNonce = extractNonce(msg);

    if (msg.type === 'host.init') {
      if (sessionNonce !== null && incomingNonce !== sessionNonce) {
        return;
      }
      if (incomingNonce !== null) {
        sessionNonce = incomingNonce;
      }
      ready = true;
      drainQueue();
      applyHostHints(msg, doc);
      if (typeof handlers.onInit === 'function') {
        handlers.onInit(msg);
      }
      return;
    }

    if (sessionNonce !== null && incomingNonce !== sessionNonce) {
      return;
    }

    if (msg.type === 'host.invoke.result') {
      const requestId = msg.request_id;
      if (!isValidRequestId(requestId) || !pending.has(requestId)) return;
      try {
        if (msg.ok === false) {
          throwFromFailureObject(msg, 'tool.error');
        }
        const rawPayload = 'result' in msg ? msg.result : ('payload' in msg ? msg.payload : msg);
        const unwrapped = unwrapResponse(rawPayload);
        resolvePending(requestId, unwrapped);
      } catch (err) {
        const bridgeErr =
          err instanceof BridgeError
            ? err
            : new BridgeError(err?.message || 'Failed to parse host result', 'bridge.parse_error');
        rejectPending(requestId, bridgeErr);
      }
      return;
    }

    if (msg.type === 'host.invoke.error') {
      const requestId = msg.request_id;
      if (!isValidRequestId(requestId) || !pending.has(requestId)) return;
      try {
        throwFromFailureObject(msg, 'host.invoke.error');
      } catch (err) {
        rejectPending(
          requestId,
          err instanceof BridgeError
            ? err
            : new BridgeError(err?.message || 'Host error', 'host.invoke.error')
        );
      }
      return;
    }

    if (msg.type === 'host.state.changed') {
      if (typeof handlers.onState === 'function') {
        handlers.onState(msg);
      }
      return;
    }

    if (msg.type === 'host.theme.changed') {
      applyHostHints(msg, doc);
      if (typeof handlers.onTheme === 'function') {
        handlers.onTheme(msg);
      }
      return;
    }

    if (msg.type === 'host.viewport.changed') {
      applyHostHints(msg, doc);
      if (typeof handlers.onViewport === 'function') {
        handlers.onViewport(msg);
      }
    }
  }

  function invoke(tool, toolArguments = {}, options = {}) {
    if (closed) {
      return Promise.reject(new BridgeError('Bridge connection is closed.', 'bridge.closed'));
    }
    if (typeof tool !== 'string' || !tool.trim()) {
      return Promise.reject(new BridgeError('Tool name must be a non-empty string.', 'bridge.invalid_tool', null, 400));
    }

    if (options.requestId !== undefined && !isValidRequestId(options.requestId)) {
      return Promise.reject(
        new BridgeError('Provided request_id violates ^[A-Za-z0-9._-]{1,64}$.', 'bridge.invalid_request_id', null, 400)
      );
    }

    const requestId = options.requestId || makeRequestId(tool.slice(0, 10));
    if (!isValidRequestId(requestId)) {
      return Promise.reject(new BridgeError('Generated request_id is invalid.', 'bridge.invalid_request_id', null, 400));
    }

    const envelope = {
      protocol: BRIDGE_PROTOCOL,
      version: BRIDGE_VERSION,
      type: 'app.invoke',
      app_id: safeAppId,
      request_id: requestId,
      tool: tool.trim(),
      arguments: isPlainObject(toolArguments) ? toolArguments : {},
    };
    if (sessionNonce !== null) {
      envelope.session_nonce = sessionNonce;
    }

    const timeoutMs =
      typeof options.timeoutMs === 'number' &&
      Number.isFinite(options.timeoutMs) &&
      options.timeoutMs > 0
        ? options.timeoutMs
        : DEFAULT_INVOKE_TIMEOUT_MS;

    const now = Date.now();
    const deadline = now + timeoutMs;

    return new Promise((resolve, reject) => {
      const job = {
        requestId,
        envelope,
        timeoutMs,
        deadline,
        timer: null,
        timerToken: null,
        settled: false,
        resolve,
        reject,
      };
      invokeQueue.push(job);
      drainQueue(now);
      if (!closed && !job.settled && job.timer === null && invokeQueue.includes(job)) {
        const token = {};
        job.timerToken = token;
        job.timer = setTimeout(() => {
          if (job.timerToken !== token) return;
          timeoutJob(job);
        }, Math.max(0, job.deadline - now));
      }
    });
  }

  function requestState(extra = {}) {
    if (closed) return;
    const requestId = makeRequestId('state');
    const envelope = {
      protocol: BRIDGE_PROTOCOL,
      version: BRIDGE_VERSION,
      type: 'app.state.request',
      app_id: safeAppId,
      request_id: requestId,
    };
    if (isPlainObject(extra) && Object.keys(extra).length > 0) {
      envelope.payload = extra;
    }
    if (sessionNonce !== null) {
      envelope.session_nonce = sessionNonce;
    }
    try {
      postToParent(envelope);
    } catch (_err) {
      // Non-fatal if host is not attached yet.
    }
  }

  function disconnect() {
    if (closed) return;
    closed = true;
    if (win && typeof win.removeEventListener === 'function') {
      win.removeEventListener('message', onMessage);
    }
    while (invokeQueue.length > 0) {
      const queued = invokeQueue.shift();
      clearJobTimer(queued);
      if (!queued.settled) {
        queued.settled = true;
        queued.reject(new BridgeError('Bridge disconnected.', 'bridge.disconnected'));
      }
    }
    for (const [reqId, entry] of pending.entries()) {
      clearJobTimer(entry.job);
      if (entry.job) {
        entry.job.settled = true;
      }
      entry.reject(new BridgeError('Bridge disconnected.', 'bridge.disconnected'));
      pending.delete(reqId);
    }
  }

  if (win && typeof win.addEventListener === 'function') {
    win.addEventListener('message', onMessage);
    try {
      postToParent({
        protocol: BRIDGE_PROTOCOL,
        version: BRIDGE_VERSION,
        type: 'app.ready',
        app_id: safeAppId,
      });
    } catch (_err) {
      // Allow standalone rendering without throwing during startup.
    }
  }

  return {
    appId: safeAppId,
    invoke,
    requestState,
    disconnect,
    isReady: () => ready,
    getSessionNonce: () => sessionNonce,
  };
}

export const createBridge = connect;

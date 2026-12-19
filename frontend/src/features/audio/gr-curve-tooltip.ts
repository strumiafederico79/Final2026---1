import { lg } from '../../core/lgmdm';
import { setupCanvasResize } from '../../core/utils';
// gr-curve-tooltip.ts — curva GR del preview + tooltip "por que suena asi"
// (roadmap #20, parte front).
//
// Dibuja la curva de reduccion de ganancia (comp / glue) del preview a lo
// largo del tiempo — mismas curvas que samplea timeline-meters.ts (chain_meters
// .comp/.glue curve[] + meters_timeline) — y al hover/click en un punto
// muestra un tooltip con los valores en ese instante, con desglose por
// etapa SI el backend ya envia `chain_meters.stage_report` (campo OPCIONAL:
// mientras no llegue, el tooltip degrada elegante a las metricas globales
// y las curvas; NUNCA rompe).
//
// Datos: evento `lgmdm:preview-telemetry` (preview-controller.ts polling de
// GET /preview/meters/{source_id}). No polla: consume el mismo evento.

// ── Types (subset del payload de /preview/meters) ──────────────

/** Desglose por etapa — campo OPCIONAL que agrega el backend en chain_meters. */
export interface StageReportEntry {
  stage: string;
  [k: string]: unknown;
}

interface TimelineBlock {
  peak_db?: number;
  rms_db?: number;
  lufs?: number;
  stereo_corr?: number;
}

interface StageCurves {
  gr_db?: number;
  curve?: number[];
  curve_hop_ms?: number;
}

interface ChainMetersPayload {
  comp?: StageCurves;
  glue?: StageCurves;
  /** Desglose por etapa: presente solo cuando el backend ya lo envia. */
  stage_report?: StageReportEntry[];
  meters_timeline?: { timeline?: TimelineBlock[]; hop_ms?: number; [k: string]: unknown };
  [key: string]: unknown;
}

interface TelemetryPayload {
  chain_meters?: ChainMetersPayload;
  meters?: ChainMetersPayload;
  true_peak_db?: number;
  analysis_after?: { true_peak_db?: number; [k: string]: unknown };
  [key: string]: unknown;
}

interface GrCurveState {
  comp: { curve: number[]; hop: number } | null;
  glue: { curve: number[]; hop: number } | null;
  timeline: TimelineBlock[] | null;
  timelineHop: number;
  stageReport: StageReportEntry[] | null;
  truePeakDb: number | null;
}

// ── Module state ───────────────────────────────────────────────

let state: GrCurveState = emptyState();
let strip: HTMLDivElement | null = null;
let canvas: HTMLCanvasElement | null = null;
let tooltip: HTMLDivElement | null = null;
let pinned = false;
let cleanupResize: (() => void) | null = null;
// Los listeners globales (Esc / click fuera) se registran UNA sola vez:
// bindCanvas puede correr de nuevo si el strip se recrea con otro preview.
let globalCloseBound = false;

function emptyState(): GrCurveState {
  return { comp: null, glue: null, timeline: null, timelineHop: 33, stageReport: null, truePeakDb: null };
}

const GR_MAX_DB = 12; // escala vertical de la curva (0 a -12 dB)

// ── Extraccion del payload ─────────────────────────────────────

function num(v: unknown): number | null {
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function extractState(telemetry: TelemetryPayload | null | undefined): GrCurveState {
  const next = emptyState();
  if (!telemetry || typeof telemetry !== 'object') return next;
  // El backend manda chain_meters; algunos shapes usan "meters" (mismo
  // fallback que timeline-meters.ts). stage_report viaja en chain_meters.
  const chain = (telemetry.chain_meters || telemetry.meters || {}) as ChainMetersPayload;
  if (chain.comp?.curve?.length && chain.comp.curve_hop_ms) {
    next.comp = { curve: chain.comp.curve, hop: chain.comp.curve_hop_ms };
  }
  if (chain.glue?.curve?.length && chain.glue.curve_hop_ms) {
    next.glue = { curve: chain.glue.curve, hop: chain.glue.curve_hop_ms };
  }
  const tl = chain.meters_timeline;
  if (tl?.timeline?.length) {
    next.timeline = tl.timeline;
    next.timelineHop = tl.hop_ms || 33;
  }
  if (Array.isArray(chain.stage_report)) {
    next.stageReport = chain.stage_report.filter(
      (e): e is StageReportEntry => !!e && typeof e === 'object' && typeof e.stage === 'string',
    );
  }
  next.truePeakDb = num(telemetry.true_peak_db) ?? num(telemetry.analysis_after?.true_peak_db);
  return next;
}

function durationSec(s: GrCurveState): number {
  const comp = s.comp ? (s.comp.curve.length * s.comp.hop) / 1000 : 0;
  const glue = s.glue ? (s.glue.curve.length * s.glue.hop) / 1000 : 0;
  const tl = s.timeline ? (s.timeline.length * s.timelineHop) / 1000 : 0;
  return Math.max(comp, glue, tl);
}

// ── Strip (canvas) ─────────────────────────────────────────────

function ensureStrip(): void {
  if (strip && strip.isConnected) return;
  const wrap = document.getElementById('previewAudioWrap');
  if (!wrap || !wrap.parentNode) return;
  strip = document.createElement('div');
  strip.className = 'gr-curve-strip';
  strip.setAttribute('aria-label', 'Curva de reduccion de ganancia del preview (GR). Movi el puntero para ver los valores por instante.');
  canvas = document.createElement('canvas');
  canvas.className = 'gr-curve-strip-canvas';
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('tabindex', '0');
  strip.appendChild(canvas);
  wrap.parentNode.insertBefore(strip, wrap.nextSibling);
  bindCanvas(canvas);
  cleanupResize = setupCanvasResize(canvas, () => drawStrip(), { setStyle: false });
}

function removeStrip(): void {
  try { cleanupResize?.(); } catch { /* noop */ }
  cleanupResize = null;
  hideTooltip();
  strip?.remove();
  strip = null;
  canvas = null;
}

function drawStrip(): void {
  const cv = canvas;
  if (!cv) return;
  const ctx = cv.getContext('2d');
  if (!ctx) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const rect = cv.getBoundingClientRect();
  const w = Math.max(rect.width, 120);
  const h = Math.max(rect.height, 48);
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr);
    cv.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const styles = getComputedStyle(document.documentElement);
  const cGrid = styles.getPropertyValue('--ui-border')?.trim() || 'rgba(147,164,255,0.18)';
  const cComp = styles.getPropertyValue('--ui-danger')?.trim() || '#ff5f72';
  const cGlue = styles.getPropertyValue('--ui-accent')?.trim() || '#42e8ff';
  const cText = styles.getPropertyValue('--ui-muted')?.trim() || '#9ba6c4';

  const dur = durationSec(state);
  const zeroY = 10;
  const bottom = h - 14;

  // Linea 0 dB + grid.
  ctx.strokeStyle = cGrid;
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(0, zeroY); ctx.lineTo(w, zeroY); ctx.stroke();
  for (const g of [3, 6, 9]) {
    const y = zeroY + ((bottom - zeroY) * g) / GR_MAX_DB;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
  }
  ctx.fillStyle = cText;
  ctx.font = '9px system-ui, -apple-system, sans-serif';
  ctx.textAlign = 'left';
  ctx.fillText('0 dB', 4, zeroY - 2);
  ctx.fillText(`-${GR_MAX_DB} dB`, 4, bottom);

  if (!dur) {
    ctx.fillStyle = cText;
    ctx.fillText('Sin curva GR del preview todavia', 10, h / 2);
    return;
  }

  const drawCurve = (entry: { curve: number[]; hop: number } | null, color: string): void => {
    if (!entry) return;
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    const n = entry.curve.length;
    for (let i = 0; i < n; i++) {
      const x = (i / Math.max(1, n - 1)) * w;
      const gr = Math.min(0, Math.max(-GR_MAX_DB, Number(entry.curve[i]) || 0));
      const y = zeroY + ((bottom - zeroY) * Math.abs(gr)) / GR_MAX_DB;
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.stroke();
  };
  drawCurve(state.glue, cGlue);
  drawCurve(state.comp, cComp);

  // Tick de duracion al final.
  ctx.fillStyle = cText;
  ctx.textAlign = 'right';
  const mm = Math.floor(dur / 60);
  const ss = Math.floor(dur % 60);
  ctx.fillText(`${mm}:${String(ss).padStart(2, '0')}`, w - 4, h - 3);
  ctx.textAlign = 'left';
  ctx.fillText('GR comp', 30, zeroY - 2);
  ctx.fillStyle = cComp;
  ctx.fillRect(20, zeroY - 8, 8, 2);
  ctx.fillStyle = cGlue;
  ctx.fillRect(20 + 62, zeroY - 8, 8, 2);
  ctx.fillStyle = cText;
  ctx.fillText('glue', 30 + 62, zeroY - 2);
}

// ── Muestreo por instante ──────────────────────────────────────

interface InstantSample {
  tSec: number;
  compDb: number | null;
  glueDb: number | null;
  lufs: number | null;
}

function sampleAt(fraction: number): InstantSample | null {
  const dur = durationSec(state);
  if (!dur) return null;
  const tSec = Math.min(dur, Math.max(0, fraction * dur));
  const sample = (entry: { curve: number[]; hop: number } | null): number | null => {
    if (!entry) return null;
    const idx = Math.max(0, Math.min(entry.curve.length - 1, Math.floor((tSec * 1000) / entry.hop)));
    return num(entry.curve[idx]);
  };
  let lufs: number | null = null;
  if (state.timeline?.length) {
    const idx = Math.max(0, Math.min(state.timeline.length - 1, Math.floor((tSec * 1000) / state.timelineHop)));
    lufs = num(state.timeline[idx]?.lufs);
  }
  return { tSec, compDb: sample(state.comp), glueDb: sample(state.glue), lufs };
}

function fmtDb(v: number | null): string {
  return v == null ? '--' : `${v.toFixed(1)} dB`;
}

function stageValue(entry: StageReportEntry, keys: string[]): number | null {
  for (const k of keys) {
    const v = num(entry[k]);
    if (v != null) return v;
  }
  return null;
}

const STAGE_LABELS: Record<string, string> = {
  comp: 'compresor', compressor: 'compresor', glue: 'glue', limiter: 'limiter',
  mb: 'multibanda', deess: 'de-esser', parallel: 'paralelo', ms_comp: 'ms comp',
};

function stageLabel(stage: string): string {
  return STAGE_LABELS[stage.toLowerCase()] || stage;
}

// ── Tooltip ────────────────────────────────────────────────────

function ensureTooltip(): HTMLDivElement {
  if (tooltip) return tooltip;
  tooltip = document.createElement('div');
  tooltip.className = 'gr-curve-tooltip';
  tooltip.id = 'grCurveTooltip';
  tooltip.setAttribute('role', 'tooltip');
  tooltip.setAttribute('aria-label', 'Detalle por instante de la cadena de mastering');
  tooltip.setAttribute('aria-hidden', 'true');
  document.body.appendChild(tooltip);
  return tooltip;
}

function hideTooltip(): void {
  pinned = false;
  if (tooltip) {
    tooltip.setAttribute('aria-hidden', 'true');
    tooltip.classList.remove('is-visible');
  }
}

function showTooltip(clientX: number, clientY: number, fraction: number, pinnedNow: boolean): void {
  const sample = sampleAt(fraction);
  const tt = ensureTooltip();
  if (!sample) { hideTooltip(); return; }
  pinned = pinnedNow;

  const mm = Math.floor(sample.tSec / 60);
  const ss = Math.floor(sample.tSec % 60);
  const parts: string[] = [];
  if (sample.compDb != null) parts.push(`compresor ${fmtDb(sample.compDb)}`);
  if (sample.glueDb != null) parts.push(`glue ${fmtDb(sample.glueDb)}`);

  const stageRows = (state.stageReport || []).map((entry) => {
    const gr = stageValue(entry, ['gr_db', 'gain_reduction_db', 'reduction_db']);
    if (gr == null) return '';
    return `<div class="gr-tooltip-row gr-tooltip-stage"><span>${escapeStage(stageLabel(entry.stage))}</span><b>${fmtDb(gr)}</b></div>`;
  }).join('');

  const rows: string[] = [];
  if (sample.lufs != null) rows.push(`<div class="gr-tooltip-row"><span>LUFS momentario</span><b>${sample.lufs.toFixed(1)}</b></div>`);
  if (state.truePeakDb != null) rows.push(`<div class="gr-tooltip-row"><span>True peak</span><b>${state.truePeakDb.toFixed(1)} dBTP</b></div>`);

  tt.innerHTML = `
    <div class="gr-tooltip-head">${mm}:${String(ss).padStart(2, '0')}</div>
    ${parts.length ? `<div class="gr-tooltip-summary">En este punto: ${escapeStage(parts.join(', '))}</div>` : '<div class="gr-tooltip-summary">Sin reduccion de ganancia en este punto.</div>'}
    ${sample.compDb != null ? `<div class="gr-tooltip-row"><span>Compresor</span><b>${fmtDb(sample.compDb)}</b></div>` : ''}
    ${sample.glueDb != null ? `<div class="gr-tooltip-row"><span>Glue</span><b>${fmtDb(sample.glueDb)}</b></div>` : ''}
    ${rows.join('')}
    ${state.stageReport?.length ? `<div class="gr-tooltip-stage-head">Por etapa</div>${stageRows}` : ''}
  `;
  tt.setAttribute('aria-hidden', 'false');
  tt.classList.add('is-visible');
  tt.classList.toggle('is-pinned', pinned);

  // Posicionamiento sin salirse del viewport (flip arriba/abajo + clamp).
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const tw = tt.offsetWidth;
  const th = tt.offsetHeight;
  let left = clientX + 14;
  if (left + tw > vw - 8) left = clientX - tw - 14;
  left = Math.max(8, Math.min(left, vw - tw - 8));
  let top = clientY - th - 14;
  if (top < 8) top = clientY + 18;
  top = Math.max(8, Math.min(top, vh - th - 8));
  tt.style.left = `${Math.round(left)}px`;
  tt.style.top = `${Math.round(top)}px`;
}

function escapeStage(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] || c));
}

// ── Bind canvas ────────────────────────────────────────────────

function fractionFromEvent(e: PointerEvent): number {
  if (!canvas) return 0;
  const rect = canvas.getBoundingClientRect();
  return Math.min(1, Math.max(0, (e.clientX - rect.left) / Math.max(1, rect.width)));
}

function bindCanvas(cv: HTMLCanvasElement): void {
  cv.addEventListener('pointermove', (e: PointerEvent) => {
    if (pinned) return;
    showTooltip(e.clientX, e.clientY, fractionFromEvent(e), false);
  });
  cv.addEventListener('pointerleave', () => {
    if (!pinned) hideTooltip();
  });
  cv.addEventListener('pointerdown', (e: PointerEvent) => {
    e.preventDefault();
    if (pinned) { hideTooltip(); return; }
    showTooltip(e.clientX, e.clientY, fractionFromEvent(e), true);
  });
  // Accesible por teclado: Enter/Espacio ancla el tooltip en el centro.
  cv.addEventListener('keydown', (e: KeyboardEvent) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    e.preventDefault();
    if (pinned) { hideTooltip(); return; }
    const rect = cv.getBoundingClientRect();
    showTooltip(rect.left + rect.width / 2, rect.top + rect.height / 2, 0.5, true);
  });

  // Cierre: Esc y click fuera (tooltip anclado). Listeners globales unicos.
  if (!globalCloseBound) {
    globalCloseBound = true;
    window.addEventListener('keydown', (e: KeyboardEvent) => {
      if (e.key === 'Escape' && pinned) hideTooltip();
    });
    document.addEventListener('pointerdown', (e: PointerEvent) => {
      if (!pinned) return;
      const target = e.target as Node | null;
      if (tooltip && target && (tooltip === target || tooltip.contains(target))) return;
      if (canvas && target && (canvas === target || canvas.contains(target))) return;
      hideTooltip();
    });
  }
}

// ── Eventos del preview ────────────────────────────────────────

window.addEventListener('lgmdm:preview-telemetry', ((e: Event) => {
  const detail = (e as CustomEvent<{ telemetry?: TelemetryPayload }>).detail;
  const next = extractState(detail?.telemetry);
  const hasCurve = !!(next.comp || next.glue);
  if (!hasCurve) {
    state = emptyState();
    removeStrip();
    return;
  }
  state = next;
  ensureStrip();
  drawStrip();
  if (pinned) hideTooltip(); // preview nuevo: el punto anclado quedo viejo
}) as EventListener);

window.addEventListener('lgmdm:preview-ready', ((e: Event) => {
  const detail = (e as CustomEvent<{ ready?: boolean }>).detail || {};
  if (!detail.ready) {
    state = emptyState();
    removeStrip();
  }
}) as EventListener);

window.addEventListener('lgmdm:logged-out', () => {
  state = emptyState();
  removeStrip();
});

// Registro en el namespace (diagnostico/teardown desde consola).
const g = lg();
g.proFeatures = g.proFeatures || {};
g.proFeatures.grCurveTooltip = {
  hide: hideTooltip,
  hasData: () => !!(state.comp || state.glue),
};

export {};

import { audioEngine } from '../../../core/audio-engine';
// reference-diagnosis.ts — diagnostico de balance espectral cliente-side
// para el widget Reference Match (roadmap #8, "match en un clic").
//
// Compara el balance espectral del track del usuario vs la referencia
// POR BANDAS (7 bandas, mismas que el panel de referencia del master),
// midiendo en cliente: decode + FFT radix-2 + integracion de potencia
// por banda. El diff se expresa en dB RELATIVOS al espectro total de
// cada track (balance, independiente del loudness absoluto).
//
// Endpoint pendiente del backend (documentado, NO implementado aca):
//   POST /dsp/spectral-diff  → diff por bandas server-side (mas preciso,
//   con FFT multirresolucion del backend). Mientras no exista, todo el
//   computo es cliente-side con este modulo.

// ── Types ──────────────────────────────────────────────────────

export interface DiagBand {
  key: string;
  label: string;
  range: string;
  /** Energia relativa de la banda en el track del usuario (dB). */
  user_db: number;
  /** Energia relativa de la banda en la referencia (dB). */
  ref_db: number;
  /** user_db - ref_db: >0 el usuario EXCEDE a la referencia. */
  diff_db: number;
}

export interface SpectralDiagnosis {
  bands: DiagBand[];
  /** Intensidad de match sugerida (0..1, ya clampeada 0.30..0.70). */
  suggested_match_amount: number;
  /** Promedio |diff| en dB (para el resumen). */
  mean_abs_diff_db: number;
}

// ── Constantes ─────────────────────────────────────────────────

const FFT_SIZE = 4096;
/** Ventanas promediadas por track (repartidas en la region analizada). */
const WINDOWS_PER_TRACK = 24;
/** Limitar el analisis a los primeros 60 s (decode + FFT en main thread). */
const MAX_ANALYSIS_SEC = 60;

const BANDS_DEF: ReadonlyArray<{ key: string; label: string; lo: number; hi: number; range: string }> = [
  { key: 'sub_bass', label: 'Sub-graves', lo: 20, hi: 80, range: '20-80 Hz' },
  { key: 'bass', label: 'Graves', lo: 80, hi: 250, range: '80-250 Hz' },
  { key: 'low_mid', label: 'Low-Mid', lo: 250, hi: 800, range: '250-800 Hz' },
  { key: 'mid', label: 'Medios', lo: 800, hi: 2500, range: '0.8-2.5k Hz' },
  { key: 'high_mid', label: 'High-Mid', lo: 2500, hi: 6000, range: '2.5-6k Hz' },
  { key: 'presence', label: 'Presencia', lo: 6000, hi: 12000, range: '6-12k Hz' },
  { key: 'air', label: 'Aire', lo: 12000, hi: 20000, range: '12-20k Hz' },
];

/** Escala de las barras: |diff| maximo representado (dB). */
const DIFF_BAR_SCALE_DB = 12;

// ── DSP: FFT radix-2 iterativa (in-place, reutiliza buffers) ───

const hannWindow: Float32Array = (() => {
  const w = new Float32Array(FFT_SIZE);
  for (let i = 0; i < FFT_SIZE; i++) {
    w[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (FFT_SIZE - 1));
  }
  return w;
})();

const fftRe = new Float32Array(FFT_SIZE);
const fftIm = new Float32Array(FFT_SIZE);
const fftRev = new Uint32Array(FFT_SIZE);
(() => {
  // Tabla de bit-reversal precalculada (FFT_SIZE es potencia de 2).
  const bits = Math.log2(FFT_SIZE);
  for (let i = 0; i < FFT_SIZE; i++) {
    let r = 0;
    for (let b = 0; b < bits; b++) if (i & (1 << b)) r |= 1 << (bits - 1 - b);
    fftRev[i] = r;
  }
})();

/** FFT radix-2 in-place sobre fftRe/fftIm (espectro de una ventana). */
function fftInPlace(): void {
  const n = FFT_SIZE;
  for (let i = 0; i < n; i++) {
    const j = fftRev[i];
    if (j > i) {
      let t = fftRe[i]; fftRe[i] = fftRe[j]; fftRe[j] = t;
      t = fftIm[i]; fftIm[i] = fftIm[j]; fftIm[j] = t;
    }
  }
  for (let size = 2; size <= n; size <<= 1) {
    const half = size >> 1;
    const step = (2 * Math.PI) / size;
    for (let i = 0; i < n; i += size) {
      for (let j = 0; j < half; j++) {
        const angle = step * j;
        const wr = Math.cos(angle);
        const wi = -Math.sin(angle);
        const a = i + j;
        const b = a + half;
        const xr = fftRe[b] * wr - fftIm[b] * wi;
        const xi = fftRe[b] * wi + fftIm[b] * wr;
        fftRe[b] = fftRe[a] - xr;
        fftIm[b] = fftIm[a] - xi;
        fftRe[a] += xr;
        fftIm[a] += xi;
      }
    }
  }
}

// ── Espectro por banda de un Blob de audio ─────────────────────

/**
 * Decode + mixdown mono + FFT de ~24 ventanas repartidas en la region
 * analizada. Devuelve la energia RELATIVA por banda (dB, normalizada
 * al total del espectro) en el orden de BANDS_DEF.
 */
export async function computeBandBalanceDb(blob: Blob): Promise<number[]> {
  const buf = await audioEngine.decode(await blob.arrayBuffer());
  const sr = buf.sampleRate;
  const chL = buf.getChannelData(0);
  const chR = buf.numberOfChannels > 1 ? buf.getChannelData(1) : null;

  const totalSec = Math.min(buf.duration, MAX_ANALYSIS_SEC);
  const totalSamples = Math.floor(totalSec * sr);
  if (totalSamples < FFT_SIZE) {
    throw new Error('El audio es demasiado corto para medir el balance (min ~0.1 s).');
  }

  // Potencia promedio por bin a lo largo de las ventanas.
  const power = new Float64Array(FFT_SIZE / 2 + 1);
  let windows = 0;
  const span = totalSamples - FFT_SIZE;
  for (let w = 0; w < WINDOWS_PER_TRACK; w++) {
    const start = Math.floor((w / Math.max(1, WINDOWS_PER_TRACK - 1)) * span);
    for (let i = 0; i < FFT_SIZE; i++) {
      const s = chR ? 0.5 * (chL[start + i] + chR[start + i]) : chL[start + i];
      fftRe[i] = s * hannWindow[i];
      fftIm[i] = 0;
    }
    fftInPlace();
    for (let k = 0; k <= FFT_SIZE / 2; k++) {
      power[k] += fftRe[k] * fftRe[k] + fftIm[k] * fftIm[k];
    }
    windows++;
  }
  if (!windows) throw new Error('No se pudieron analizar ventanas del audio.');

  const binHz = sr / FFT_SIZE;
  const bandPower = BANDS_DEF.map((b) => {
    const kLo = Math.max(1, Math.floor(b.lo / binHz));
    const kHi = Math.min(FFT_SIZE / 2, Math.ceil(b.hi / binHz));
    let sum = 0;
    for (let k = kLo; k <= kHi; k++) sum += power[k];
    return sum / windows;
  });
  const totalPower = bandPower.reduce((a, v) => a + v, 0);
  if (!(totalPower > 0)) throw new Error('El audio analizado esta en silencio.');
  // Balance relativo: 10*log10(banda / total). Silencio en una banda →
  // piso -80 dB para no domar el grafico con -Inf.
  return bandPower.map((p) => (p > 0 ? 10 * Math.log10(p / totalPower) : -80));
}

// ── Diagnostico completo (target vs referencia) ────────────────

/** Intensidad sugerida: diff chico → match suave; diff grande → match fuerte. Clamp 30-70%. */
export function suggestMatchAmount(bands: DiagBand[]): number {
  const diffs = bands.map((b) => Math.abs(b.diff_db));
  const mean = diffs.reduce((a, v) => a + v, 0) / (diffs.length || 1);
  const pct = 30 + mean * 12;
  return Math.round(Math.min(70, Math.max(30, pct)) / 5) * 5;
}

export async function computeSpectralDiagnosis(target: Blob, reference: Blob): Promise<SpectralDiagnosis> {
  const [userBalance, refBalance] = await Promise.all([
    computeBandBalanceDb(target),
    computeBandBalanceDb(reference),
  ]);
  const bands: DiagBand[] = BANDS_DEF.map((b, i) => ({
    key: b.key,
    label: b.label,
    range: b.range,
    user_db: userBalance[i] ?? -80,
    ref_db: refBalance[i] ?? -80,
    diff_db: (userBalance[i] ?? -80) - (refBalance[i] ?? -80),
  }));
  const diffs = bands.map((b) => Math.abs(b.diff_db));
  const meanAbsDiff = diffs.reduce((a, v) => a + v, 0) / (diffs.length || 1);
  return {
    bands,
    suggested_match_amount: suggestMatchAmount(bands) / 100,
    mean_abs_diff_db: meanAbsDiff,
  };
}

// ── Render HTML (barras horizontales con signo) ────────────────

function esc(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c] || c));
}

function fmtSigned(db: number): string {
  return `${db > 0 ? '+' : ''}${db.toFixed(1)} dB`;
}

/**
 * Pinta el diagnostico en `container`. Verde: diff < 1.5 dB (parejos).
 * Rojo: el usuario EXCEDE a la referencia en esa banda. Azul: le falta.
 */
export function renderSpectralDiagnosis(container: HTMLElement, diag: SpectralDiagnosis): void {
  const rows = diag.bands.map((b) => {
    const ad = Math.abs(b.diff_db);
    const widthPct = Math.min(100, (ad / DIFF_BAR_SCALE_DB) * 50);
    const over = b.diff_db > 0;
    const ok = ad < 1.5;
    const warn = !ok && ad < 4;
    const color = ok ? 'var(--ui-good)' : warn ? 'var(--ui-warn)' : over ? 'var(--ui-danger)' : 'var(--ui-accent)';
    const side = over ? 'left:50%' : 'right:50%';
    const glyph = ok ? '✓' : over ? '▲' : '▼';
    const hint = ok ? 'parejo' : over ? 'tu track excede' : 'a tu track le falta';
    return `
    <div class="match-diag-row" title="${esc(b.label)} (${esc(b.range)}): usuario ${b.user_db.toFixed(1)} dB vs referencia ${b.ref_db.toFixed(1)} dB (relativos)">
      <span class="match-diag-label">${esc(b.label)} <small>${esc(b.range)}</small></span>
      <span class="match-diag-bar">
        <span class="match-diag-bar-zero" aria-hidden="true"></span>
        <span class="match-diag-bar-fill" style="width:${widthPct.toFixed(1)}%;${side};background:${color}" aria-hidden="true"></span>
      </span>
      <span class="match-diag-diff" style="color:${color}">${glyph} ${fmtSigned(b.diff_db)}</span>
      <span class="match-diag-hint">${hint}</span>
    </div>`;
  }).join('');

  container.innerHTML = `
    <div class="match-diag">
      <div class="match-diag-summary">
        Diferencia promedio <b>${diag.mean_abs_diff_db.toFixed(1)} dB</b> ·
        intensidad sugerida <b>${Math.round(diag.suggested_match_amount * 100)}%</b>
      </div>
      ${rows}
      <div class="match-diag-legend">
        <span style="color:var(--ui-danger)">▲ excede</span>
        <span style="color:var(--ui-accent)">▼ falta</span>
        <span style="color:var(--ui-good)">✓ parejo (&lt;1.5 dB)</span>
      </div>
    </div>`;
}

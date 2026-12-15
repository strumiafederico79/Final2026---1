import { lgmdm } from '../../core/lgmdm';
// features/workspace/sliders-ui.ts — Sliders, tabs multiband, workflow rail.
//
// Carga tras `core/state.ts` (necesita el state) y antes de `mastering-actions.ts`
// (los sliders alimentan el payload de mastering).
//

import { SLIDERS_META, type SliderMetaEntry } from '../../data/sliders-meta';

// ── Formatters canónicos (single source of truth) ──────────────────────
// F5.7 — Usado por sliders-ui via lookup contra sliders-meta JSON.

type Fmt = (v: unknown) => string;

const F: Record<string, Fmt> = {
  signedDb: (v) => (Number(v) >= 0 ? '+' : '') + Number(v).toFixed(1) + ' dB',
  signedDb2: (v) => (Number(v) >= 0 ? '+' : '') + Number(v).toFixed(2),
  db: (v) => {
    const n = Number(v);
    if (!Number.isFinite(n)) return '—';
    return `${n >= 0 ? '+' : ''}${n.toFixed(1)} dB`;
  },
  hz: (v) => Math.round(Number(v)) + ' Hz',
  hzRaw: (v) => Number(v) + ' Hz',
  khz: (v) => (Number(v) >= 1000 ? (Number(v) / 1000).toFixed(1) + ' kHz' : Math.round(Number(v)) + ' Hz'),
  khzRaw: (v) => (Number(v) >= 1000 ? (Number(v) / 1000).toFixed(1) + ' kHz' : Number(v) + ' Hz'),
  khzFloat1: (v) => (Number(v) >= 1000 ? (Number(v) / 1000).toFixed(1) + ' kHz' : Number(v) + ' Hz'),
  ms: (v) => Math.round(Number(v)) + ' ms',
  ms1: (v) => Number(v).toFixed(1) + ' ms',
  ratio: (v) => Number(v).toFixed(1) + ':1',
  q: (v) => Number(v).toFixed(1),
  lufs: (v) => Number(v).toFixed(1) + ' LUFS',
  multi: (v) => parseFloat(String(v)).toFixed(2) + 'x',
  multi2: (v) => parseFloat(String(v)).toFixed(2),
  pct: (v) => Math.round(Number(v) * 100) + '%',
  int: (v) => Math.round(Number(v)).toString(),
  intPct: (v) => Math.round(Number(v)) + '%',
  linearToDbT: (v) => {
    const db = 20 * Math.log10(Math.max(Number(v), 1e-9));
    return (db >= 0 ? '+' : '') + db.toFixed(1) + ' dBTP';
  },
  parseSignedDb: (v) => (Number(v) >= 0 ? '+' : '') + parseFloat(String(v)).toFixed(1) + ' dB',
  parseHzKhz: (v) => {
    const n = Number(v);
    return n >= 1000 ? (n / 1000).toFixed(1) + ' kHz' : Math.round(n) + ' Hz';
  },
  parseRatio: (v) => parseFloat(String(v)).toFixed(1) + ':1',
  parseMs1: (v) => parseFloat(String(v)).toFixed(1) + ' ms',
  parseMs: (v) => Math.round(Number(v)) + ' ms',
  parseRatio1: (v) => parseFloat(String(v)).toFixed(1) + ':1',
  parseHzKhzF: (v) => {
    const n = Number(v);
    return n >= 1000 ? (n / 1000).toFixed(1) + ' kHz' : Math.round(n) + ' Hz';
  },
  parseHzKhzRaw: (v) => {
    const n = Number(v);
    return n >= 1000 ? (n / 1000).toFixed(1) + ' kHz' : n + ' Hz';
  },
  parseSignedDbAlt: (v) => (Number(v) >= 0 ? '+' : '') + parseFloat(String(v)).toFixed(1) + ' dB',
  float2: (v) => parseFloat(String(v)).toFixed(2),
  float2_dB: (v) => parseFloat(String(v)).toFixed(1) + ' dB',
  float2_ms: (v) => parseFloat(String(v)).toFixed(1) + ' ms',
  float2_ratio: (v) => parseFloat(String(v)).toFixed(1) + ':1',
  float1Db: (v) => Number(v).toFixed(1) + ' dB',
  float1s: (v) => parseFloat(String(v)).toFixed(1) + ' s',
  plusDb: (v) => '+' + Number(v).toFixed(1) + ' dB',
};

// ── Estado del módulo ──────────────────────────────────────────────────

const controller = new AbortController();
const { signal } = controller;

// HMR-safe: si ya estaba bindado, no re-bind
const lg = lgmdm();

// ── Sliders desde sliders-meta ─────────────────────────────────────────

const sliders: Array<[string, string, Fmt]> = (SLIDERS_META as readonly SliderMetaEntry[]).map(({ id, vid, fmt }) => [id, vid, F[fmt] || String]);

// Delegación: UN listener global 'input' para todos los sliders (antes 146
// listeners individuales). setValues() despacha 'input' burbujeante, así que
// la delegación cubre sliders programáticos y presets. Los fills iniciales
// van en idle (fuera del camino crítico de boot).
const sliderFmtById = new Map<string, [string, Fmt]>();
sliders.forEach(([sid, vid, fmt]) => sliderFmtById.set(sid, [vid, fmt]));
document.addEventListener('input', (e) => {
  const t = e.target as HTMLInputElement | null;
  if (!t || !t.id) return;
  const entry = sliderFmtById.get(t.id);
  if (!entry) return;
  // Detent central (C4.3): en bipolares (min<0<max), cerca del 0 se asienta en 0.
  const minN = parseFloat(t.min);
  const maxN = parseFloat(t.max);
  const stepN = parseFloat(t.step) || 1;
  if (Number.isFinite(minN) && Number.isFinite(maxN) && minN < 0 && maxN > 0 &&
      Math.abs(parseFloat(t.value)) <= stepN / 2) {
    t.value = '0';
  }
  const text = entry[1](parseFloat(t.value));
  t.title = text;
  const v = document.getElementById(entry[0]);
  if (v) v.textContent = text;
}, { signal });

// Reset a default (C4.1): doble-click o Cmd/Ctrl+click sobre un slider
// registrado lo vuelve a su valor inicial (defaultValue del markup) y
// dispara 'input' burbujeante para badges, mirrors y collect.
function resetSliderFromEvent(target: EventTarget | null): void {
  const el = target as HTMLInputElement | null;
  if (!el || el.type !== 'range' || !el.id || !sliderFmtById.has(el.id)) return;
  el.value = el.defaultValue;
  el.dispatchEvent(new Event('input', { bubbles: true }));
}
document.addEventListener('dblclick', (e) => resetSliderFromEvent(e.target), { signal });
document.addEventListener('click', (e) => {
  if (!e.ctrlKey && !e.metaKey) return;
  resetSliderFromEvent(e.target);
}, { signal });

// Ajuste fino (C4.1): Shift+fleo el paso/formato a 1/5 del step de forma
// temporal. El input nativo sanitiza el valor al step vigente, así que el
// paso fino se instala solo durante el gesto (keydown puntual o el drag
// con Shift apretado) y se restaura al terminar.
function fineStepOf(el: HTMLInputElement): number {
  return (parseFloat(el.step) || 1) / 5;
}
function fmtStep(n: number): string {
  return String(Number(n.toFixed(10)));
}
document.addEventListener('keydown', (e) => {
  if (!e.shiftKey) return;
  const t = e.target as HTMLInputElement | null;
  if (!t || t.type !== 'range' || !t.id || !sliderFmtById.has(t.id)) return;
  if (!['ArrowUp', 'ArrowRight', 'ArrowLeft', 'ArrowDown'].includes(e.key)) return;
  e.preventDefault();
  const dir = e.key === 'ArrowUp' || e.key === 'ArrowRight' ? 1 : -1;
  const minN = parseFloat(t.min) || 0;
  const maxN = parseFloat(t.max) || 100;
  const origStep = t.step || '1';
  const fine = fineStepOf(t);
  const stepped = minN + Math.round((parseFloat(t.value) + dir * fine - minN) / fine) * fine;
  const clamped = Math.min(maxN, Math.max(minN, stepped));
  t.step = fmtStep(fine);
  t.value = fmtStep(clamped);
  t.step = origStep;
  t.dispatchEvent(new Event('input', { bubbles: true }));
}, { signal });
document.addEventListener('pointerdown', (e) => {
  if (!e.shiftKey) return;
  const t = e.target as HTMLInputElement | null;
  if (!t || t.type !== 'range' || !t.id || !sliderFmtById.has(t.id)) return;
  if (t.dataset.fineStepSaved) return;
  const origStep = t.step || '1';
  t.dataset.fineStepSaved = origStep;
  t.step = fmtStep(fineStepOf(t));
  const restore = (): void => {
    t.step = t.dataset.fineStepSaved || origStep;
    delete t.dataset.fineStepSaved;
    window.removeEventListener('pointerup', restore);
    window.removeEventListener('pointercancel', restore);
  };
  window.addEventListener('pointerup', restore);
  window.addEventListener('pointercancel', restore);
}, { signal });

// ── Sliders inline (referencia) ────────────────────────────────────────

const inlineSliders: Array<[string, string, Fmt]> = [
  ['s-normalize-lufs', 'v-normalize-lufs', (v) => parseFloat(String(v)).toFixed(1)],
  ['s-uselufs-sensitivity', 'v-uselufs-sensitivity', (v) => Math.round(Number(v)) + '%'],
  ['s-band-count', 'v-band-count', (v) => Math.round(Number(v)).toString()],
  ['s-ref-loudness-sensitivity', 'v-ref-loudness-sensitivity', (v) => Math.round(Number(v)) + '%'],
  ['s-ref-fixed-lufs-value', 'v-ref-fixed-lufs', (v) => parseFloat(String(v)).toFixed(1)],
  ['s-ref-max-lufs', 'v-ref-max-lufs', (v) => parseFloat(String(v)).toFixed(1)],
  ['s-ref-eq-passes', 'v-ref-eq-passes', (v) => Math.round(Number(v)).toString()],
  ['s-ref-crest-amount', 'v-ref-crest-amount', (v) => Math.round(Number(v)).toString()],
  ['s-ref-spectral-dyn-amount', 'v-ref-spectral-dyn-amount', (v) => Math.round(Number(v)).toString()],
  ['s-ref-spectral-dyn-bins', 'v-ref-spectral-dyn-bins', (v) => Math.round(Number(v)).toString()],
  ['s-ref-parallel-mix', 'v-ref-parallel-mix', (v) => Math.round(Number(v)).toString()],
  ['s-ref-parallel-thr', 'v-ref-parallel-thr', (v) => parseFloat(String(v)).toFixed(0)],
  ['s-ref-parallel-ratio', 'v-ref-parallel-ratio', (v) => parseFloat(String(v)).toFixed(1)],
  ['s-ref-parallel-makeup', 'v-ref-parallel-makeup', (v) => Math.round(Number(v)).toString()],
  ['s-ref-mb-sat-mix', 'v-ref-mb-sat-mix', (v) => Math.round(Number(v)).toString()],
  ['s-ref-mb-sat-low', 'v-ref-mb-sat-low', (v) => Math.round(Number(v)).toString()],
  ['s-ref-mb-sat-mid', 'v-ref-mb-sat-mid', (v) => Math.round(Number(v)).toString()],
  ['s-ref-mb-sat-high', 'v-ref-mb-sat-high', (v) => Math.round(Number(v)).toString()],
  ['s-ref-gentle-ceil', 'v-ref-gentle-ceil', (v) => parseFloat(String(v)).toFixed(1)],
  ['s-ref-gentle-rel', 'v-ref-gentle-rel', (v) => Math.round(Number(v)).toString()],
];

inlineSliders.forEach(([sid, vid, fmt]) => sliderFmtById.set(sid, [vid, fmt]));

// Fills iniciales en idle (antes 146 textContent síncronos al importar).
const fillAllSliderValues = (): void => {
  sliderFmtById.forEach(([vid, fmt], sid) => {
    const s = document.getElementById(sid) as HTMLInputElement | null;
    if (!s) return;
    const text = fmt(parseFloat(s.value));
    s.title = text;
    const v = document.getElementById(vid);
    if (v) v.textContent = text;
  });
};
if (typeof window.requestIdleCallback === 'function') {
  window.requestIdleCallback(fillAllSliderValues, { timeout: 1000 });
} else {
  setTimeout(fillAllSliderValues, 0);
}
// El fragmento Cadena/Salida llega tarde: rellenar sus readouts al inyectarse.
window.addEventListener('lgmdm:cadena-injected', () => fillAllSliderValues(), { once: true });

// ── Multiband tabs (ARIA tablist + roving tabindex + arrow keys) ──────

const getMbTabs = (): HTMLElement[] => Array.from(document.querySelectorAll<HTMLElement>('.mb-tab'));

function selectMbTab(idx: number): void {
  const mbTabs = getMbTabs();
  const tab = mbTabs[idx];
  if (!tab) return;
  mbTabs.forEach((t, i) => {
    const selected = i === idx;
    t.classList.toggle('active', selected);
    t.setAttribute('aria-selected', String(selected));
    t.setAttribute('tabindex', selected ? '0' : '-1');
  });
  const band = tab.dataset.band;
  if (!band) {
    const error = new Error('[LGMDM DOM CONTRACT] 02-sliders-ui: .mb-tab is missing data-band');
    console.debug(error);
    throw error;
  }
  document.querySelectorAll<HTMLElement>('.mb-panel').forEach((p) => p.classList.remove('active'));
  const panel = document.getElementById(`mb-panel-${band}`);
  if (!panel) {
    const error = new Error(`[LGMDM DOM CONTRACT] 02-sliders-ui: mb-panel-${band} not found`);
    console.debug(error);
    throw error;
  }
  panel.classList.add('active');
}

function initMbTabs(): void {
  getMbTabs().forEach((tab, idx) => {
    if (tab.dataset.mbBound === '1') return;
    tab.dataset.mbBound = '1';
    tab.addEventListener('click', () => selectMbTab(idx), { signal });
    tab.addEventListener('keydown', (e) => {
      const mbTabs = getMbTabs();
      const ne = e as KeyboardEvent;
      if (ne.key === 'ArrowRight' || ne.key === 'ArrowDown') {
        ne.preventDefault();
        const next = (idx + 1) % mbTabs.length;
        selectMbTab(next);
        mbTabs[next]?.focus();
      } else if (ne.key === 'ArrowLeft' || ne.key === 'ArrowUp') {
        ne.preventDefault();
        const prev = (idx - 1 + mbTabs.length) % mbTabs.length;
        selectMbTab(prev);
        mbTabs[prev]?.focus();
      } else if (ne.key === 'Home') {
        ne.preventDefault();
        selectMbTab(0);
        mbTabs[0]?.focus();
      } else if (ne.key === 'End') {
        ne.preventDefault();
        selectMbTab(mbTabs.length - 1);
        mbTabs[mbTabs.length - 1]?.focus();
      }
    }, { signal });
  });
}
initMbTabs();
window.addEventListener('lgmdm:cadena-injected', initMbTabs, { once: true });

// ── Workflow rail / etapas ─────────────────────────────────────────────

function getWorkflowCards(): HTMLDetailsElement[] {
  return Array.from(document.querySelectorAll<HTMLDetailsElement>('.process-card-collapsible'));
}
const workflowChips = Array.from(document.querySelectorAll<HTMLElement>('.workflow-chip'));

function syncWorkflowState(): void {
  const workflowCards = getWorkflowCards();
  const openIndex = workflowCards.findIndex((card) => card.open);
  const currentIndex = openIndex >= 0 ? openIndex : 0;
  workflowChips.forEach((chip, index) => {
    chip.classList.toggle('active', index === currentIndex);
    chip.classList.toggle('done', index < currentIndex);
    chip.style.cursor = 'pointer';
  });
}

function initWorkflowCards(): void {
  getWorkflowCards().forEach((card, index) => {
    card.dataset.stageIndex = String(index);
    if (card.dataset.workflowBound === '1') return;
    card.dataset.workflowBound = '1';
    card.addEventListener('toggle', syncWorkflowState, { signal });
  });
}
initWorkflowCards();
window.addEventListener('lgmdm:cadena-injected', () => {
  initWorkflowCards();
  syncWorkflowState();
}, { once: true });

workflowChips.forEach((chip, index) => {
  chip.setAttribute('role', 'button');
  chip.setAttribute('tabindex', '0');
  chip.setAttribute('aria-label', `Ir al paso ${index + 1}`);
  chip.addEventListener('click', () => {
    getWorkflowCards().forEach((card, cardIndex) => {
      card.open = cardIndex === index;
    });
    syncWorkflowState();
  }, { signal });
  chip.addEventListener('keydown', (e) => {
    const ne = e as KeyboardEvent;
    if (ne.key === 'Enter' || ne.key === ' ') {
      ne.preventDefault();
      chip.click();
    }
  }, { signal });
});

syncWorkflowState();

// ── CTA "Ir a Presets" desde empty state del workspace ────────────────

document.getElementById('gotoPresetsSidebar')?.addEventListener('click', () => {
  const grid = document.getElementById('presetGrid');
  if (grid) {
    grid.scrollIntoView({ behavior: 'smooth', block: 'start' });
    const first = grid.querySelector<HTMLElement>('.preset-btn');
    if (first) setTimeout(() => first.focus({ preventScroll: true }), 250);
  }
}, { signal });

// ── API pública (window.LGMDM.sliders) ─────────────────────────────────

function getValues(): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [sid] of sliders) {
    const el = document.getElementById(sid) as HTMLInputElement | null;
    if (el) out[sid] = parseFloat(el.value);
  }
  for (const [sid] of inlineSliders) {
    const el = document.getElementById(sid) as HTMLInputElement | null;
    if (el) out[sid] = parseFloat(el.value);
  }
  return out;
}

function setValues(values: Record<string, number>): void {
  for (const [id, val] of Object.entries(values)) {
    const el = document.getElementById(id) as HTMLInputElement | null;
    if (el) {
      el.value = String(val);
      el.dispatchEvent(new Event('input', { bubbles: true }));
    }
  }
}

function teardown(): void {
  controller.abort();
}

// HMR idempotency: si el módulo se re-ejecuta, abortamos el controller anterior
if (lg.slidersBound) {
  // No podemos acceder al controller anterior (es local), pero los listeners
  // con signal:{signal} no se re-bindearán si el módulo viejo fue GC'd.
  // El nuevo controller empieza limpio.
}
lg.slidersBound = true;

// Exponer API
const slidersApi = (lg.sliders = lg.sliders || {}) as Record<string, unknown>;
(slidersApi as { init: () => void }).init = () => {
  // Re-init si es necesario (los listeners ya están bindados por el side-effect).
};
(slidersApi as { getValues: () => Record<string, number> }).getValues = getValues;
(slidersApi as { setValues: (v: Record<string, number>) => void }).setValues = setValues;
(slidersApi as { teardown: () => void }).teardown = teardown;

// Cleanup en beforeunload
window.addEventListener('beforeunload', teardown, { once: true });

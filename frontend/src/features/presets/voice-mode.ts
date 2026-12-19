import { lgmdm } from '../../core/lgmdm';
import { client } from '../../core/api';
import { showToast } from '../../core/ui';
import { ensureCadenaFragment, isCadenaInjected } from '../workspace/cadena-fragment';
// voice-mode.ts — Modo "Voz hablada" (podcast), roadmap #14 (parte front).
//
// Pre-carga los valores base del modo EN LOS CONTROLES del master (mismo
// camino que la carga de un preset: window.applyPresetToUI) y marca el
// modo como activo. SOLO PRE-CARGA: despues el usuario retoca lo que
// quiera (el modo no bloquea ni re-aplica nada).
//
// TODO: lee GET /voice/preset (canonico); fallback al const local.
// Mientras tanto los defaults viven en VOICE_PROFILE_DEFAULTS y
// loadVoiceProfile() INTENTA el fetch y cae al const si falla.

// ── Perfil canonico del modo voz hablada ───────────────────────
// Claves = parametros del POST /master / preview (mapa inverso en
// features/canvas/params-builder.ts PARAM_TO_ELEMENT).
const VOICE_PROFILE_DEFAULTS: Record<string, unknown> = {
  // Loudness objetivo podcast: -16 LUFS (activa la normalizacion LUFS).
  use_lufs_normalize: true,
  loudness_target: -16,
  // HP 80 Hz: limpia rumble de microfono.
  hp_cutoff: 80,
  // Compresor ratio 3:1 (habla con dinamica controlada pero natural).
  comp_ratio: 3,
  // De-esser agresivo en 6 kHz: la etapa "De-esser dedicado" del chain
  // es el dynamic EQ (s-dyneq-*). Agresivo = ratio alto + threshold bajo
  // + reduccion maxima considerable.
  dyneq_bypass: false,
  dyneq_freq: 6000,
  dyneq_q: 3,
  dyneq_threshold_db: -32,
  dyneq_ratio: 8,
  dyneq_max_reduction_db: -10,
  // Techo -1.5 dBTP: el slider s-ceiling espera valor lineal; el mapper
  // de applyPresetToUI normaliza limiter_ceiling_db → lineal solo para
  // las claves "limiter_ceiling_db"/"ceiling_db", asi que pasamos dB.
  limiter_ceiling_db: -1.5,
};

export interface VoiceProfile {
  source: 'backend' | 'defaults';
  params: Record<string, unknown>;
}

/** Intenta GET /voice/preset (endpoint canonico del backend); si no existe
 * (404/red) cae al const local. Respuesta esperada: {preset, meta}. */
export async function loadVoiceProfile(): Promise<VoiceProfile> {
  try {
    const res = await client.get('/voice/preset', { timeoutMs: 5000, maxRetries: 0 });
    if (res.ok) {
      const data = (await res.json()) as Record<string, unknown>;
      if (data && typeof data === 'object' && Object.keys(data).length) {
        const params = (data.preset && typeof data.preset === 'object')
          ? (data.preset as Record<string, unknown>)
          : data;
        return { source: 'backend', params };
      }
    }
  } catch {
    // Endpoint aun no deployado o sin sesion: fallback silencioso al const.
  }
  return { source: 'defaults', params: { ...VOICE_PROFILE_DEFAULTS } };
}

// ── Estado del modo (solo marca visual + flag; no bloquea nada) ──

let voiceModeActive = false;

function setVoiceModeUi(active: boolean, source: VoiceProfile['source'] | null): void {
  voiceModeActive = active;
  const btn = document.getElementById('btnVoiceMode');
  if (btn) {
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', String(active));
  }
  const status = document.getElementById('presetLoadStatus');
  if (status) {
    status.textContent = active
      ? (source === 'backend'
        ? 'Modo voz hablada precargado (perfil del servidor) — podes retocar los controles.'
        : 'Modo voz hablada precargado (perfil base) — podes retocar los controles.')
      : '';
  }
}

function isActive(): boolean {
  return voiceModeActive;
}

/** Aplica el perfil del modo voz a los controles del master. */
export async function applyVoiceMode(): Promise<number> {
  const profile = await loadVoiceProfile();
  const apply = (window as unknown as { applyPresetToUI?: (p: Record<string, unknown>) => number }).applyPresetToUI;
  if (typeof apply !== 'function') return 0;
  let applied = apply(profile.params);
  // Los sliders del chain viven en el fragmento lazy de Cadena: si todavia
  // no se inyecto, asegurarla y re-aplicar (mismo guard que presets/IA).
  if (applied === 0 && !isCadenaInjected()) {
    await ensureCadenaFragment();
    applied = apply(profile.params);
  }
  if (applied > 0) setVoiceModeUi(true, profile.source);
  return applied;
}

function toggleVoiceMode(): void {
  const btn = document.getElementById('btnVoiceMode');
  if (voiceModeActive) {
    // Segundo click: solo apaga la marca del modo (no revierte parametros:
    // el modo es SOLO pre-carga, lo retocado por el usuario se respeta).
    setVoiceModeUi(false, null);
    showToast('Modo voz hablada desmarcado — tus ajustes actuales quedan como estan.', 'info', 3500);
    return;
  }
  void applyVoiceMode()
    .then((applied) => {
      if (applied > 0) {
        showToast(`Modo voz hablada: ${applied} parametros precargados en la cadena.`, 'success', 3500);
      } else {
        showToast('No se pudo precargar el modo voz: controles no disponibles todavia.', 'warning', 4000);
      }
    })
    .catch((err: unknown) => {
      showToast('Error aplicando el modo voz hablada.', 'error', 4000);
      if (typeof console !== 'undefined') console.debug('[voice-mode] apply failed', err);
    });
}

// ── Bootstrap (idempotente; el boton vive en index.html, no en el
// fragmento lazy, asi que el bind es directo con guard dataset) ──

function bindVoiceModeButton(): void {
  const btn = document.getElementById('btnVoiceMode');
  if (!btn || btn.dataset.voiceModeBound === '1') return;
  btn.dataset.voiceModeBound = '1';
  btn.addEventListener('click', toggleVoiceMode);
}

const g = lgmdm();
g.presets = g.presets || {};
g.presets.voiceMode = {
  load: loadVoiceProfile,
  apply: applyVoiceMode,
  isActive,
  bind: bindVoiceModeButton,
};

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', bindVoiceModeButton, { once: true });
} else {
  bindVoiceModeButton();
}

// features/workspace/delivery-check.ts — Panel de chequeo de entrega por
// plataforma (recomendación LANDR-gap #5, parte FE).
//
// Backend: POST /delivery/check {lufs, true_peak_db, lra?} → tabla por
// plataforma con turn-down del normalizador, effective LUFS y safety del
// true-peak (routers/delivery.py — mismo PLATFORM_LOUDNESS_TARGETS que el
// resto del backend).
//
// UI: tarjeta compacta "Chequeo de entrega (normalización de streaming)"
// con una fila por plataforma; se monta tras completar un master con los
// valores de analysis_after. La plataforma elegida por el usuario (si la
// hay) se resalta.

import { lgmdm } from '../../core/lgmdm';
import { escapeHtml } from '../../core/ui';

type LgApiRequired = NonNullable<ReturnType<typeof lgmdm>['api']> & {
  client: NonNullable<NonNullable<ReturnType<typeof lgmdm>['api']>['client']>;
  apiBase: NonNullable<NonNullable<ReturnType<typeof lgmdm>['api']>['apiBase']>;
};

interface PlatformReport {
  platform: string;
  target_lufs: number;
  true_peak_ceiling_db: number;
  turn_down_db: number;
  effective_lufs: number;
  true_peak_after_db: number;
  true_peak_safe: boolean;
  true_peak_safe_if_boosted: boolean;
  summary: string;
}

interface DeliveryResponse {
  master: { lufs: number; true_peak_db: number; lra: number | null };
  platforms: Record<string, PlatformReport>;
  highlighted?: PlatformReport | null;
}

const PLATFORM_LABELS: Record<string, string> = {
  spotify: 'Spotify',
  youtube: 'YouTube',
  apple_music: 'Apple Music',
  tidal: 'Tidal',
  club: 'Club',
  cd: 'CD',
};

function lgApi(): LgApiRequired {
  const a = lgmdm().api;
  if (!a?.client || !a.apiBase) throw new Error('[delivery-check] api bridge no disponible');
  return a as LgApiRequired;
}

/**
 * Monta el panel de delivery-check en `mountId` (creándolo si no existe)
 * usando las métricas del master. Best-effort: si el endpoint falla, el
 * panel simplemente no aparece (nunca interrumpe el flujo del master).
 */
export async function renderDeliveryCheck(
  mountId: string,
  lufs: number,
  truePeakDb: number,
  lra?: number | null,
  highlightPlatform?: string | null,
): Promise<void> {
  const api = lgApi();
  let host = document.getElementById(mountId);
  if (!host) {
    host = document.createElement('div');
    host.id = mountId;
    // Justo antes de la zona de acciones (download/AB) del resultado.
    const btn = document.getElementById('btnDownload');
    if (btn?.parentElement) btn.parentElement.insertBefore(host, btn);
    else document.getElementById('resultsPanel')?.appendChild(host);
  }
  host.innerHTML = '<div style="font-size:.75rem;opacity:.6;padding:.4rem;">⏳ Chequeo de entrega…</div>';
  try {
    const res = await api.client.post(`${api.apiBase()}/delivery/check`, {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        lufs, true_peak_db: truePeakDb,
        ...(lra != null && Number.isFinite(lra) ? { lra } : {}),
        ...(highlightPlatform ? { platform: highlightPlatform } : {}),
      }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = (await res.json()) as DeliveryResponse;
    renderPanel(host, data, highlightPlatform || null);
  } catch (e) {
    host.innerHTML = '';
    console.debug('[delivery-check] omitido:', e);
  }
}

function renderPanel(host: HTMLElement, data: DeliveryResponse, highlight: string | null): void {
  const rows = Object.values(data.platforms).map((p) => {
    const isHi = highlight === p.platform;
    const safe = p.true_peak_safe;
    const turn = p.turn_down_db;
    const turnTxt = Math.abs(turn) < 0.05
      ? '<span style="opacity:.55;">sin cambios</span>'
      : `<strong style="color:var(--ui-warn, #e8a020);">${turn.toFixed(1)} dB ↓</strong>`;
    return `
      <div style="display:flex;justify-content:space-between;gap:.6rem;padding:.22rem .1rem;font-size:.75rem;
                  ${isHi ? 'background:var(--ui-surface-2, rgba(255,255,255,.05));border-left:2px solid var(--ui-accent-2, #2bd4a0);padding-left:.45rem;' : ''}
                  ${!safe ? 'opacity:1;' : ''}">
        <span style="min-width:5.6rem;font-weight:${isHi ? 600 : 400};">${escapeHtml(PLATFORM_LABELS[p.platform] || p.platform)}</span>
        <span style="opacity:.7;min-width:5rem;">target ${p.target_lufs.toFixed(0)} LUFS</span>
        <span style="min-width:7.5rem;">${turnTxt} → ${p.effective_lufs.toFixed(1)} LUFS</span>
        <span title="True-peak post-normalización ${p.true_peak_after_db.toFixed(1)} dBFS vs techo ${p.true_peak_ceiling_db.toFixed(1)}">${safe ? '✓ TP' : '⚠ TP'}</span>
      </div>`;
  }).join('');

  const master = data.master;
  host.innerHTML = `
    <div style="border:1px solid var(--ui-muted, rgba(255,255,255,.2));border-radius:.5rem;padding:.55rem .7rem;margin:.5rem 0;">
      <div style="display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:.3rem;">
        <strong style="font-size:.82rem;">🚚 Chequeo de entrega</strong>
        <span style="font-size:.72rem;opacity:.7;">Tu master: ${master.lufs.toFixed(1)} LUFS · TP ${master.true_peak_db.toFixed(1)} dBFS</span>
      </div>
      <div style="margin-top:.35rem;">${rows}</div>
      <div style="font-size:.7rem;opacity:.55;margin-top:.3rem;">
        Los normalizadores de streaming bajan el volumen de masters por encima del target —
        el loudness real con el que te escuchan es "→ LUFS". ${highlight ? `Plataforma elegida resaltada.` : ''}
      </div>
    </div>`;
}

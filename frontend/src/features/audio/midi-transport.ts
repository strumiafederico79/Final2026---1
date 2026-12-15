// midi-transport.ts — Transporte del preview por Web MIDI (opcional).
//
// Mapa (documentado en el tooltip del botón del header):
//   Nota C4 (60)  -> play/pause del preview
//   Nota C#4 (61) -> stop (pause + retrocede al inicio)
//
// Solo Chrome/Edge exponen Web MIDI y exigen contexto seguro + gesto del
// usuario: la conexión se pide recién tras el primer pointerdown/keydown
// (o al activar el toggle del header). Sin soporte, el botón queda
// deshabilitado y todo es no-op silencioso. La preferencia se persiste en
// localStorage (`lgmdm-midi-enabled`): default habilitado si hay soporte.
import { lgmdm } from '../../core/lgmdm';

const STORAGE_KEY = 'lgmdm-midi-enabled';
const NOTE_TOGGLE = 60; // C4
const NOTE_STOP = 61; // C#4

const supported = typeof navigator !== 'undefined' && 'requestMIDIAccess' in navigator;

function readEnabledPref(): boolean {
  try {
    return localStorage.getItem(STORAGE_KEY) !== '0';
  } catch {
    return true;
  }
}

function writeEnabledPref(on: boolean): void {
  try {
    localStorage.setItem(STORAGE_KEY, on ? '1' : '0');
  } catch {
    /* ignore */
  }
}

let enabled = readEnabledPref();
let access: MIDIAccess | null = null;

function previewAudio(): HTMLAudioElement | null {
  return document.querySelector<HTMLAudioElement>('#previewAudioWrap audio');
}

function onMidiMessage(e: MIDIMessageEvent): void {
  const data = e.data;
  if (!data || data.length < 3) return;
  const status = data[0] & 0xf0;
  const note = data[1];
  const velocity = data[2];
  if (status !== 0x90 || velocity === 0) return; // solo Note On
  const audio = previewAudio();
  if (!audio) return;
  if (note === NOTE_TOGGLE) {
    if (audio.paused) {
      void audio.play().catch(() => {});
    } else {
      audio.pause();
    }
  } else if (note === NOTE_STOP) {
    audio.pause();
    audio.currentTime = 0;
  }
}

function attachInputs(): void {
  if (!access) return;
  access.inputs.forEach((input) => {
    input.onmidimessage = onMidiMessage;
  });
}

async function connectMidi(): Promise<void> {
  if (!supported || access) return;
  try {
    access = await navigator.requestMIDIAccess();
  } catch {
    access = null;
    return;
  }
  attachInputs();
  access.onstatechange = () => attachInputs();
}

function disconnectMidi(): void {
  if (access) {
    access.inputs.forEach((input) => {
      input.onmidimessage = null;
    });
    access.onstatechange = null;
    access = null;
  }
}

function refreshButton(): void {
  const btn = document.getElementById('midi-toggle-btn') as HTMLButtonElement | null;
  if (!btn) return;
  btn.disabled = !supported;
  btn.setAttribute('aria-pressed', String(enabled && supported));
  btn.setAttribute(
    'aria-label',
    !supported
      ? 'Control MIDI no soportado en este navegador'
      : enabled
        ? 'Desactivar control MIDI'
        : 'Activar control MIDI',
  );
  btn.title = supported
    ? 'MIDI: C4 play/pause del preview · C#4 stop'
    : 'Web MIDI no soportado en este navegador (Chrome/Edge)';
}

function initMidiTransport(): void {
  const btn = document.getElementById('midi-toggle-btn') as HTMLButtonElement | null;
  if (btn && btn.dataset.midiBound !== '1') {
    btn.dataset.midiBound = '1';
    btn.addEventListener('click', () => {
      enabled = !enabled;
      writeEnabledPref(enabled);
      if (enabled) {
        void connectMidi();
      } else {
        disconnectMidi();
      }
      refreshButton();
    });
  }
  refreshButton();
  // Activación tras el primer gesto (permiso Web MIDI + autoplay policy).
  if (supported && enabled) {
    const activate = (): void => {
      if (enabled) void connectMidi();
    };
    window.addEventListener('pointerdown', activate, { once: true });
    window.addEventListener('keydown', activate, { once: true });
  }
}

// Auto-boot (mismo patrón que theme/switcher).
const _g = lgmdm();
if (!_g.midiBound) {
  _g.midiBound = true;
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => initMidiTransport(), { once: true });
  } else {
    initMidiTransport();
  }
}

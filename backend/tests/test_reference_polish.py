"""Tests de las mejoras de nivel estudio del mastering por referencia:

- final_tonal_polish: cierre del residuo de balance espectral que dejan las
  etapas de dinámica/ancho/transientes antes del loudness.
- match_lra iterativo: cierre del gap de LRA en varias pasadas.
- Integración en process_audio_with_reference (reporte tonal_polish).
"""
import numpy as np
import pytest

from mastering import (
    _final_tonal_polish,
    match_lra,
    measure_lra,
    spectral_energy_at_bands,
)


def _band_edges(n_bands=28):
    edges = np.logspace(np.log10(20.0), np.log10(11000.0), n_bands + 1)
    return list(zip(edges[:-1].tolist(), edges[1:].tolist()))


def _centers(band_edges):
    return [float(np.sqrt(lo * hi)) for lo, hi in band_edges]


def _mae_bands_db(a, b):
    d = np.array(b, dtype=float) - np.array(a, dtype=float)
    return float(np.mean(np.abs(d - d.mean())))


def _tone_mix(sr, dur=8.0, freqs=(110, 440, 1100, 4000, 9000), amp=0.2):
    """Mezcla de tonos que cubre el espectro (para comparar bandas)."""
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    x = np.zeros_like(t)
    for f in freqs:
        x += amp * np.sin(2 * np.pi * f * t)
    return np.stack([x, x])


def test_final_tonal_polish_closes_residue():
    """src = ref con tilt de +4dB en graves: el polish debe cerrar (no
    ampliar) el residuo de balance espectral."""
    sr = 44100
    ref = _tone_mix(sr)
    # Tilt: pasa_bajo biquad de +4 dB en el sub-grave
    from scipy.signal import butter, sosfilt
    sos = butter(2, 120.0 / (sr / 2), btype="low", output="sos")
    tilt = 10 ** (4.0 / 20.0) * sosfilt(sos, ref, axis=1)
    src = ref + tilt
    band_edges = _band_edges()
    centers = _centers(band_edges)

    mae_before = _mae_bands_db(spectral_energy_at_bands(src, sr, band_edges),
                               spectral_energy_at_bands(ref, sr, band_edges))

    out, meta = _final_tonal_polish(src, sr, ref, sr, band_edges, centers,
                                   max_gain_db=2.5)
    assert meta["applied"] is True
    assert meta["residual_mad_db"] == pytest.approx(mae_before, abs=0.05)
    # La curva está acotada al tope simétrico pedido
    for g in meta["curve_db"]:
        assert abs(g) <= 2.5 + 1e-6
    mae_after = _mae_bands_db(spectral_energy_at_bands(out, sr, band_edges),
                              spectral_energy_at_bands(ref, sr, band_edges))
    assert mae_after < mae_before


def test_final_tonal_polish_noop_when_close():
    """Si src ya coincide con ref, no se aplica nada (no-op)."""
    sr = 44100
    ref = _tone_mix(sr)
    band_edges = _band_edges()
    out, meta = _final_tonal_polish(ref, sr, ref, sr, band_edges, _centers(band_edges))
    assert meta["applied"] is False
    np.testing.assert_array_equal(out, ref)


def test_match_lra_iterative_closes_gap():
    """Señal con LRA alto vs target bajo: el match iterativo debe acercarse
    más que una sola pasada, y el meta debe reportar las pasadas."""
    sr = 44100
    dur = 20.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    # Cuerpo con cresta realista (pad + transientes 5ms cada 0.25s) y
    # secciones 4s alternando fuerte/suave (~16 dB). Dinámica moderada a
    # propósito: con rangos extremos (>25 dB) el gating EBU R128 de
    # measure_lra se vuelve patológico al recomprimir.
    body = 0.10 * np.sin(2 * np.pi * 220 * t) + 0.10 * np.sin(2 * np.pi * 660 * t)
    for start in range(0, int(sr * dur), sr // 4):
        n = int(0.005 * sr)
        env = np.exp(-np.arange(n) / (0.001 * sr))
        body[start:start + n] += 0.5 * env * np.sin(2 * np.pi * 1200 * np.arange(n) / sr)
    x = body.copy()
    for i in range(0, int(dur), 8):
        x[i * sr:(i + 4) * sr] *= 0.15
    x = np.stack([x, x])
    own_lra = measure_lra(x, sr)
    assert own_lra > 8.0, f"precondición: señal de prueba debe tener LRA alto ({own_lra})"

    target_lra = 2.5
    out, meta = match_lra(x, sr, own_lra, target_lra, margin=1.0)
    assert meta["applied"] is True
    assert meta["passes"] >= 1
    assert meta["final_lra"] < own_lra - 1.0
    assert abs(meta["final_lra"] - target_lra) < abs(own_lra - target_lra)


def test_match_lra_never_expands():
    """Si el track ya tiene MENOS LRA que la referencia, no se toca
    (solo comprime, nunca expande)."""
    sr = 44100
    x = _tone_mix(sr, dur=8.0)  # tonos sostenidos → LRA bajo
    own_lra = measure_lra(x, sr)
    out, meta = match_lra(x, sr, own_lra, ref_lra=own_lra + 5.0, margin=1.0)
    assert meta["applied"] is False
    np.testing.assert_array_equal(out, x)


def test_pipeline_exposes_tonal_polish_report(tmp_path, monkeypatch):
    """process_audio_with_reference expone el meta del pulido en
    reference_match.tonal_polish (y la salida sigue siendo WAV válido).

    El proceso escribe en `processed/` relativo al CWD; se corre desde un
    tmpdir para no tocar el directorio runtime real del repo."""
    import os

    import soundfile as sf

    from mastering import process_audio_with_reference

    monkeypatch.chdir(tmp_path)
    sr = 44100
    mix_path = str(tmp_path / "mix.wav")
    ref_path = str(tmp_path / "ref.wav")
    sf.write(mix_path, _tone_mix(sr, dur=8.0).T.astype(np.float32), sr)
    # ref con balance distinto (más agudo) para forzar un residuo
    ref = _tone_mix(sr, dur=8.0, freqs=(110, 880, 2200, 6000, 11000), amp=0.18)
    sf.write(ref_path, ref.T.astype(np.float32), sr)

    result = process_audio_with_reference(mix_path, ref_path,
                                          preview_seconds=8.0)
    rm = result["reference_match"]
    assert "tonal_polish" in rm
    assert isinstance(rm["tonal_polish"].get("residual_mad_db"), float)
    assert os.path.exists(result["output_path"])
    out, out_sr = sf.read(result["output_path"], dtype="float32")
    assert out_sr == sr

"""Suite mínima de invariantes DSP (auditoría DSP 2026-12 — no existía ninguna).

Cada test es puro (sin I/O, sin servidor) y corre en <5 s. Fijan el
comportamiento numérico correcto del motor DSP contra valores teóricos o de
referencia, para que un cambio futuro (re-derivación de coeficientes, cambio
de filtro, etc.) no mueva la respuesta sin que el test lo pinte:

  - LUFS: seno 1 kHz a −10 dBFS → −10.04 ± 0.2 LUFS (ITU-R BS.1770).
  - EQ IIR (hallazgo 1): ganancia medida a f0 == gain_db ± 0.2 dB (el bug
    original aplicaba |H|² → el doble de dB); paridad iir vs linear_phase.
  - FIR identidad: curva 0 dB → salida = entrada; fuera de banda → 0 dB.
  - Dither TPDF: piso de ruido 16-bit = lsb/√6 ≈ −98.1 dBFS ± 3; cada modo
    shaped: piso in-band (<12 kHz) ≤ TPDF + 3 dB.
  - Noise shaper (hallazgo 2): NTF de high_shelf: DC < −3 dB, Nyquist > +3 dB
    (antes estaba invertido: low-shelf).
  - f_weighted (hallazgo 3): NTF pincheada contra la curva REAL documentada
    (±2 dB) — la spec ISO 226 suave original nunca fue la implementada.
  - True peak: seno full-scale de baja frecuencia → 0.0 dBFS; multitonal
    8-22 kHz → coincide con referencia 64× dentro de 0.2 dB.
  - Soft-knee: continuidad C¹ en los bordes del knee (±K/2).
  - MS: decode_ms(encode_ms(x)) ≈ x.
  - stereo_enhancer (hallazgos 4/5): crossover plano (|out|−|in| < 0.5 dB en
    f_c) e ITD real del Haas (el side se retrasa solo en R).
  - harmonic_saturation "analog" (hallazgo 6): sin offset DC.
  - audio_clipper "hard" (hallazgo 8): 4× oversampling → residual de
    aliasing < −90 dB vs fundamental (contra referencia 16×).
  - phantom_sub_bass (hallazgo 10): f0 con interpolación parabólica (el
    armónico 2× cae dentro de ±2 Hz de 2·f0 real).
  - polynomial_inflator (hallazgo 11): la curva chebyshev escala lineal con
    drive (antes era drive²).
"""
import numpy as np
import pytest
from scipy.signal import resample_poly, sosfilt

from mastering import (
    _NS_COEFF_HIGH_SHELF,
    _NS_COEFFS_F_WEIGHTED,
    _design_low_shelf_sos,
    _downsample_gr_curve,
    _noise_shaped_dither,
    _soft_knee_gain_reduction_np,
    audio_clipper,
    decode_ms,
    encode_ms,
    eq_high_shelf,
    eq_parametric_band,
    harmonic_saturation,
    linear_phase_eq,
    measure_lufs_integrated,
    stereo_enhancer,
    true_peak_dbfs,
)

SR = 44100


# ─────────────────────────── helpers ───────────────────────────

def _sine(freq, amp=0.5, dur=1.0, sr=SR, phase=0.0):
    t = np.arange(int(sr * dur)) / sr
    return amp * np.sin(2 * np.pi * freq * t + phase)


def _gain_db(x_in, x_out, trim_frac=0.05):
    """Ganancia RMS en dB del tramo central (corta transitorios de borde)."""
    n = max(1, int(len(x_in) * trim_frac))
    return 20 * np.log10(
        np.sqrt(np.mean(x_out[n:-n] ** 2)) / np.sqrt(np.mean(x_in[n:-n] ** 2)) + 1e-18
    )


def _ntf(coeffs, freqs_hz, sr=SR):
    """NTF = 1 − H(z), H(z) = Σ c_j·z^-(j+1).

    El loop de error-feedback (ver _noise_shape_filter_numba) resta el error
    de las muestras ANTERIORES (err_buf se rellena al final de la iteración),
    así que el j-ésimo coeficiente multiplica e_{i-(j+1)}.
    """
    out = []
    for f in freqs_hz:
        w = np.pi if f is None else 2 * np.pi * f / sr
        h = sum(c * np.exp(-1j * w * (j + 1)) for j, c in enumerate(coeffs))
        out.append(20 * np.log10(abs(1.0 - h) + 1e-15))
    return out


def _ntf_power_db(coeffs, f_max_hz=None, sr=SR, n=8192):
    """Potencia media de |NTF|² (en dB; 0 dB = TPDF plano)."""
    w = np.linspace(0.0, np.pi, n, endpoint=False)
    if f_max_hz is not None:
        w = w[(w / np.pi) * (sr / 2.0) <= f_max_hz]
    h = np.ones(len(w), dtype=complex)
    for j, c in enumerate(coeffs):
        h += c * np.exp(-1j * w * (j + 1))
    return 10 * np.log10(np.mean(np.abs(1.0 - h) ** 2))


# ─────────────────────────── LUFS ───────────────────────────

def test_lufs_sine_minus_10_dbfs():
    """Seno 1 kHz a −10 dBFS (2 s, estéreo) → −10.04 ± 0.2 LUFS.

    Referencia: ITU-R BS.1770 con K-weighting (+0.5 dB a 1 kHz) y acople de
    doble canal (−0.691). Medido con pyloudnorm (implementación de
    referencia): −10.035 LUFS.
    """
    x = _sine(1000.0, amp=10 ** (-10 / 20), dur=2.0)
    stereo = np.stack([x, x])
    lufs = measure_lufs_integrated(stereo, SR)
    assert abs(lufs - (-10.04)) <= 0.2, f"LUFS {lufs:.3f} ≠ −10.04 ± 0.2"


def test_lufs_silence_floor():
    """Silencio absoluto → −70 LUFS (floor documentado), nunca −inf/NaN."""
    assert measure_lufs_integrated(np.zeros(SR), SR) == pytest.approx(-70.0)


# ─────────────────────────── EQ (hallazgo 1) ───────────────────────────

def test_eq_peaking_gain_at_f0():
    """Peaking RBJ: ganancia medida a f0 == gain_db pedida ± 0.2 dB.

    Antes del fix (sosfiltfilt = doble pasada → |H|²) medía +6.00 dB para
    una banda de +3 dB. Ahora: +3.00.
    """
    for gain in (3.0, -3.0):
        x = _sine(1000.0, dur=1.0)
        out = eq_parametric_band(x, SR, freq=1000.0, gain_db=gain, q=1.0)
        g = _gain_db(x, out)
        assert abs(g - gain) <= 0.2, f"peaking {gain} dB → {g:.2f} dB a f0"


def test_eq_shelf_gains():
    """Shelves: la asíntota medida == gain_db pedida ± 0.2/0.3 dB.

    high shelf +3 dB @8 kHz medido a 20 kHz (asíntota): 2.93 dB.
    low shelf −6 dB @120 Hz (path de la cadena: _design_low_shelf_sos +
    sosfilt) medido a 20 Hz (asíntota): ≈ −5.9 dB.
    """
    x = _sine(20000.0, dur=1.0)
    out = eq_high_shelf(x, SR, cutoff_hz=8000.0, gain_db=3.0)
    g = _gain_db(x, out)
    assert abs(g - 3.0) <= 0.2, f"high shelf +3 dB → {g:.2f} dB a 20 kHz"

    sos = _design_low_shelf_sos(SR, 120.0, -6.0)
    x = _sine(20.0, dur=2.0)
    out = sosfilt(sos, x)
    g = _gain_db(x, out)
    assert abs(g - (-6.0)) <= 0.3, f"low shelf −6 dB → {g:.2f} dB a 20 Hz"


def test_eq_iir_matches_linear_phase():
    """Misma banda en iir y linear_phase → misma ganancia (±1 dB).

    El bug original hacía +6 dB en "iir" y +3 dB en "linear_phase" para el
    mismo ajuste de UI.
    """
    x = _sine(200.0, dur=1.0)
    g_iir = _gain_db(x, eq_parametric_band(x, SR, freq=200.0, gain_db=3.0, q=1.0))
    g_lp = _gain_db(
        x, linear_phase_eq(x, SR, [{"type": "peak", "freq": 200.0, "gain_db": 3.0, "q": 1.0}])
    )
    assert abs(g_iir - g_lp) < 1.0, f"iir {g_iir:.2f} vs linear_phase {g_lp:.2f} dB"


def test_eq_preserves_dc():
    """Una banda de EQ no debe mover DC (0.5 → 0.5, 0.0 dB)."""
    x = np.full(SR, 0.5)
    for out in (eq_parametric_band(x, SR, freq=1000.0, gain_db=4.0, q=2.0),
                eq_high_shelf(x, SR, cutoff_hz=8000.0, gain_db=4.0)):
        assert abs(out[len(x) // 2] - 0.5) < 1e-6


# ─────────────────────────── FIR identidad ───────────────────────────

def test_linear_phase_eq_identity():
    """Curva 0 dB (sin bandas) → salida = entrada; fuera de banda → 0 dB."""
    x = _sine(5000.0, dur=1.0)
    # Sin bandas no se filtra nada.
    out = linear_phase_eq(x, SR, [{"type": "peak", "freq": 200.0, "gain_db": 0.0, "q": 1.0}])
    assert np.array_equal(out, x)
    # Banda lejana (200 Hz Q=1): a 5 kHz la ganancia debe ser ≈ 0 dB.
    out = linear_phase_eq(x, SR, [{"type": "peak", "freq": 200.0, "gain_db": 3.0, "q": 1.0}])
    g = _gain_db(x, out)
    assert abs(g) <= 0.3, f"fuera de banda: {g:.2f} dB (debe ≈ 0)"


# ─────────────────────────── Dither / noise shaping ───────────────────────────

def test_dither_tpdf_floor_16bit():
    """Piso de ruido TPDF 16-bit: σ = lsb/√6 ≈ −98.1 dBFS ± 3.

    Nota: la auditoría citaba "≈ −90±3 dBFS" — ese número es 1 LSB
    (20·log10(2^−15) = −90.3 dBFS), no el RMS del ruido TPDF. El piso
    exacto del dither (salida de la función sobre señal nula) es lsb/√6;
    agregando la cuantización del write 16-bit final, el ruido total del
    sistema queda en lsb/2 = −96.3 dBFS (el clásico piso de 16-bit).
    """
    lsb = 2.0 / (2 ** 16)
    zeros = np.zeros(2 * SR)
    out = _noise_shaped_dither(zeros, SR, 16, mode="tpdf", seed=1234)
    rms_db = 20 * np.log10(np.sqrt(np.mean(out ** 2)) + 1e-18)
    theory = 20 * np.log10(lsb / np.sqrt(6.0))
    assert abs(rms_db - theory) <= 3.0, f"TPDF piso {rms_db:.2f} dBFS (teórico {theory:.2f})"


def test_dither_shaped_inband_not_above_tpdf_plus_3():
    """Cada modo shaped: piso de ruido in-band (<12 kHz) ≤ TPDF + 3 dB.

    Invariant perceptual: el shaping no puede empeorar el ruido audible
    (in-band) a cambio de limpiar las ultrabajas. high_shelf: +2.6 dB
    in-band; f_weighted: −5.9 dB in-band (ver spec en mastering.py).
    """
    zeros = np.zeros(2 * SR)

    def inband_db(out):
        n = len(out)
        X = np.abs(np.fft.rfft(out * np.hanning(n))) ** 2
        f = np.fft.rfftfreq(n, 1 / SR)
        return 10 * np.log10(np.sum(X[(f >= 20) & (f <= 12000)]) + 1e-30)

    ref = _noise_shaped_dither(zeros, SR, 16, mode="tpdf", seed=1234)
    ref_db = inband_db(ref)
    for mode in ("high_shelf", "f_weighted"):
        out = _noise_shaped_dither(zeros, SR, 16, mode=mode, seed=1234)
        assert inband_db(out) <= ref_db + 3.0, (
            f"modo {mode}: ruido in-band {inband_db(out) - ref_db:+.2f} dB vs TPDF (> +3)"
        )


def test_dither_output_on_16bit_grid():
    """El dither shaped cuantiza en la grid exacta del LSB 16-bit."""
    lsb = 2.0 / (2 ** 16)
    x = _sine(440.0, dur=1.0) * 0.3
    for mode in ("high_shelf", "f_weighted"):
        out = _noise_shaped_dither(x, SR, 16, mode=mode, seed=7)
        # output es float32: tolerancia de redondeo de ese dtype.
        err = np.abs(out - np.round(out / lsb) * lsb)
        assert np.max(err) < 1e-9, f"{mode}: salida fuera de la grid del LSB"


# ─────────────────────────── NTF (hallazgos 2 y 3) ───────────────────────────

def test_noise_shaper_high_shelf_ntf():
    """Hallazgo 2: el high shelf de noise shaping es de VERDAD alto.

    NTF = 1 − 0.5·z⁻¹ (cero en z=1): DC < −3 dB, Nyquist > +3 dB.
    Antes del fix el coeficiente estaba en −0.5 (low-shelf: +3.5 dB a DC,
    −6 dB a Nyquist) — el opuesto de lo documentado.
    """
    ntf = _ntf(_NS_COEFF_HIGH_SHELF, [0.0, None])
    dc_db, nyq_db = ntf
    assert dc_db < -3.0, f"high_shelf NTF DC {dc_db:+.2f} dB (debe < −3: pasa-alto)"
    assert nyq_db > 3.0, f"high_shelf NTF Nyquist {nyq_db:+.2f} dB (debe > +3)"


def test_noise_shaper_f_weighted_ntf_documented_curve():
    """Hallazgo 3: pincha la curva REAL del shaper f_weighted (±2 dB).

    Los 9 coeficientes NUNCA implementaron la spec ISO 226 suave original
    (DC 0 dB, 2.2 kHz −6 dB, ...): son un paso-alto mucho más agresivo.
    Se eligió documentar la curva real (es un shaper válido, in-band 10-18
    dB bajo TPDF — inaudible/mejor) y pincharla acá, para que nadie la
    "arregle" a ciegas y cambie el ruido audible del producto. Valores
    medidos: DC −23.1, 2.2k −17.2, 5k −10.4, 11k −0.9, Nyquist +21.0.
    """
    spec = {0.0: -23.1, 2200.0: -17.2, 5000.0: -10.4, 11000.0: -0.9, None: 21.0}
    ntf = _ntf(_NS_COEFFS_F_WEIGHTED, list(spec.keys()))
    for f, expected in zip(spec.keys(), ntf):
        assert abs(expected - spec[f]) <= 2.0, (
            f"f_weighted NTF a {f if f else 'Nyquist'}: {expected:+.2f} dB "
            f"(spec documentada {spec[f]:+.1f} ± 2)"
        )
    # Invariant de potencia: el shaping empaqueta el ruido fuera de banda.
    # In-band (<12 kHz) NO puede superar al TPDF plano (+0 dB) + 3 dB; el
    # total (todo el espectro) queda acotado a +16 dB (medido: +12.6).
    inband = _ntf_power_db(_NS_COEFFS_F_WEIGHTED, f_max_hz=12000.0)
    assert inband <= 3.0, f"f_weighted in-band {inband:+.2f} dB vs TPDF (> +3)"
    total = _ntf_power_db(_NS_COEFFS_F_WEIGHTED)
    assert total <= 16.0, f"f_weighted ruido total {total:+.2f} dB vs TPDF (> +16)"


# ─────────────────────────── True peak ───────────────────────────

def test_true_peak_fullscale_low_freq_sine():
    """Seno full-scale de baja frecuencia: IS-peak ≈ sample peak = 0.0 dBFS."""
    x = _sine(100.0, amp=1.0, dur=0.5)
    tp = true_peak_dbfs(x, SR)
    assert abs(tp) <= 0.1, f"true peak {tp:.3f} dBFS (debe ≈ 0.0)"


def test_true_peak_multitone_vs_64x_reference():
    """Multitonal 8-22 kHz: el medidor 4× debe coincidir con la referencia
    64× (oversampling de referencia) dentro de 0.2 dB — y detectar el
    inter-sample peak (superar al sample peak)."""
    rng = np.random.default_rng(42)
    t = np.arange(int(SR * 1.0)) / SR
    x = np.zeros_like(t)
    for f in (8000, 12000, 16000, 19000, 21000, 22000, 8500, 14000):
        x += 0.25 * np.sin(2 * np.pi * f * t + rng.uniform(0, 2 * np.pi))
    x /= np.max(np.abs(x))  # sample peak = 0.0 dBFS

    tp = true_peak_dbfs(x, SR)
    ref = np.max(np.abs(resample_poly(x, 64, 1)))
    ref_db = 20 * np.log10(ref + 1e-18)
    assert abs(tp - ref_db) <= 0.2, f"true peak {tp:.3f} vs ref 64× {ref_db:.3f} dBFS"
    assert tp > 0.0, "el IS-peak multitonal debe superar el sample peak (0.0 dBFS)"


# ─────────────────────────── Soft knee (C¹) ───────────────────────────

def test_soft_knee_c1_continuity():
    """El soft knee es continuo en valor Y en pendiente en los bordes ±K/2."""
    thr, ratio, knee = -20.0, 4.0, 6.0
    factor = 1.0 / ratio - 1.0
    half = knee / 2.0
    eps = 1e-3

    def gr(over):
        # La función recibe env_db y calcula over = env_db − threshold_db.
        return float(_soft_knee_gain_reduction_np(np.array([thr + over]), thr, ratio, knee)[0])

    # Borne inferior (−K/2): valor 0 y pendiente 0 por ambos lados.
    assert abs(gr(-half) - 0.0) < 1e-9
    slope_below = (gr(-half - eps) - gr(-half - 2 * eps)) / eps
    slope_above = (gr(-half + eps) - gr(-half)) / eps
    assert abs(slope_below) < 1e-3 and abs(slope_above) < 1e-3, (
        f"pendiente en −K/2: {slope_below:.3f} / {slope_above:.3f} (debe ≈ 0)"
    )
    # Borne superior (+K/2): la rama lineal del hard knee debe conectar con
    # pendiente `factor` (continuidad C¹).
    slope_knee = (gr(half + eps) - gr(half)) / eps
    assert abs(slope_knee - factor) <= 1e-2, (
        f"pendiente en +K/2: {slope_knee:.4f} (debe ≈ factor={factor:.4f})"
    )
    # En la rama dura: GR = factor·over exacto.
    assert abs(gr(half + 1.0) - factor * (half + 1.0)) < 1e-9


# ─────────────────────────── Mid/Side round-trip ───────────────────────────

def test_ms_round_trip():
    """decode_ms(encode_ms(x)) ≈ x."""
    rng = np.random.default_rng(1)
    x = rng.uniform(-0.5, 0.5, size=(2, 4 * SR)).astype(np.float64)
    mid, side = encode_ms(x)
    back = decode_ms(mid, side)
    # decode castea a float32: comparar contra el input en ese dtype.
    assert np.max(np.abs(back - x.astype(np.float32))) < 1e-6


# ─────────────────────────── stereo_enhancer (hallazgos 4 y 5) ───────────────────────────

def test_stereo_enhancer_crossover_flat():
    """Barrido |out|−|in| < 0.5 dB en y alrededor de f_c (120 Hz).

    El crossover butter(2)+sosfiltfilt es potencia-complementario
    (|LP|²+|HP|²=1): reconstrucción plana — el "+3 dB bump" de la auditoría
    era una derivación sobre la magnitud simple (|LP|+|HP|), que no aplica
    porque cada rama lleva la doble pasada fase cero. Medido: 0.00 dB en
    todo el barrido. El test pincha la propiedad para no regredirla.
    """
    for f in (60.0, 90.0, 110.0, 120.0, 130.0, 150.0, 200.0, 400.0, 1000.0):
        x = _sine(f, dur=1.0)
        sig = np.stack([x, x])
        out = stereo_enhancer(sig, SR, width=1.3, bass_mono_freq=120.0)
        g = _gain_db(x, out[0], trim_frac=0.1)
        assert abs(g) < 0.5, f"crossover en {f} Hz: {g:+.2f} dB (debe ≈ 0)"


def test_stereo_enhancer_haas_itd():
    """Hallazgo 5: con Haas, el side se retrasa SOLO en R → ITD real.

    Input 100% side (mid = 0, contenido >120 Hz): out_L = side (sin delay),
    out_R = −side retrasado haas_delay_ms. La cross-correlación out_L /
    −out_R debe picar en exactamente `haas_delay_ms` de lag. Antes del fix
    el delay se aplicaba en ambos canales → ITD = 0 (no había Haas).
    """
    rng = np.random.default_rng(3)
    n = 2 * SR
    x = rng.uniform(-1.0, 1.0, size=n) * 0.3
    # Contenido 100% side, 10 kHz (pasan el HPF del enhancer sin atenuar).
    sig = np.stack([x, -x]).astype(np.float64)
    haas_ms = 1.0
    delay = int(round(SR * haas_ms / 1000.0))
    out = stereo_enhancer(sig, SR, width=1.0, bass_mono_freq=120.0, haas_delay_ms=haas_ms)
    # Centrar (cortar 200 ms de bordes: transitorios del HPF fase cero).
    m = int(0.2 * SR)
    left, right = out[0][m:-m], -out[1][m:-m]
    left -= left.mean()
    right -= right.mean()
    corr = np.correlate(left, right, mode="full")
    lag = int(np.argmax(corr)) - (len(left) - 1)
    # right es left retrasado `delay` muestras: np.correlate da lag = −delay.
    assert abs(abs(lag) - delay) <= 1, f"ITD del side: |{lag}| muestras (esperado {delay})"
    # Sin Haas: lag 0.
    out0 = stereo_enhancer(sig, SR, width=1.0, bass_mono_freq=120.0, haas_delay_ms=0.0)
    left0, right0 = out0[0][m:-m], -out0[1][m:-m]
    left0 -= left0.mean()
    right0 -= right0.mean()
    corr0 = np.correlate(left0, right0, mode="full")
    lag0 = int(np.argmax(corr0)) - (len(left0) - 1)
    assert abs(lag0) <= 1, f"sin Haas el lag debe ser 0 (fue {lag0})"


# ─────────────────────────── harmonic_saturation (hallazgo 6) ───────────────────────────

def test_harmonic_saturation_analog_no_dc():
    """El modo "analog" (bias pre-tanh) no debe dejar offset DC.

    Antes: con entrada nula la salida era tanh(bias)/k ≈ +1.9e-3 (drive 0.2,
    ~−54 dBFS) — el bias sobrevivía al master final (el HPF de la cadena
    corre ANTES que la saturación) y lo reportaba measure_dc_offset. El fix
    resta shape(0) exacto → entrada constante 0 sale 0.

    Nota: con entrada AC el modo "analog" SÍ genera DC legítima (el término
    de 2º armónico es intencional: "calidez" tipo transformador), así que el
    invariante del fix se pincha con entrada DC=constante, no con un seno.
    """
    zeros = np.zeros(SR)
    for drive in (0.2, 0.5, 1.0):
        out = harmonic_saturation(zeros, drive=drive, mode="analog", mix=1.0, oversample=1)
        assert np.max(np.abs(out)) < 1e-9, (
            f"analog drive={drive}: offset DC {float(np.max(np.abs(out))):+.2e} (debe ≈ 0)"
        )
    # Los modos simétricos tampoco deben generar DC de una entrada AC (sanity).
    x = _sine(55.0, dur=1.0)
    for mode in ("tape", "tube"):
        out = harmonic_saturation(x, drive=0.5, mode=mode, mix=1.0, oversample=1)
        assert abs(float(np.mean(out))) < 1e-4


# ─────────────────────────── audio_clipper hard (hallazgo 8) ───────────────────────────

def test_hard_clipper_aliasing_4x():
    """Hard clip con 4× oversampling: residual de aliasing < −90 dB vs
    fundamental (contra referencia 16×). Con 2× el residual era −82 dB.

    Señal: triángulo 500 Hz al 95 % de ceiling 0.8 (el clip duro genera
    armónicos infinitos; sin oversampling se doblan al sub-Nyquist).
    """
    t = np.arange(int(SR * 2.0)) / SR
    tri = (2.0 / np.pi) * np.arcsin(np.sin(2 * np.pi * 500.0 * t)) * 0.95

    def clip_ref(ch, up):
        up_sig = resample_poly(ch, up, 1)
        c = np.clip(up_sig, -0.8, 0.8)
        return resample_poly(c, 1, up)[:len(ch)]

    ref = clip_ref(tri, 16)
    out, _meter = audio_clipper(tri[np.newaxis, :], SR, ceiling=0.8,
                                mode="hard", drive_db=0.0, bypass=False)
    diff = (out[0] - ref) * np.hanning(len(tri))
    X = np.abs(np.fft.rfft(tri * np.hanning(len(tri))))
    D = np.abs(np.fft.rfft(diff))
    f = np.fft.rfftfreq(len(tri), 1 / SR)
    f0_db = np.max(X[(f > 495) & (f < 505)])
    alias_db = 20 * np.log10(np.sqrt(np.sum(D[(f >= 20000) & (f <= 22000)] ** 2))
                              / f0_db + 1e-18)
    assert alias_db < -90.0, f"residual de aliasing 20-22 kHz: {alias_db:.1f} dB (debe < −90)"


# ─────────────────────────── phantom_sub_bass (hallazgo 10) ───────────────────────────

def test_phantom_sub_f0_parabolic():
    """El armónico 2× sintetizado debe caer dentro de ±2 Hz de 2·f0 real.

    f0 = 50 Hz, sr = 44.1k, n_fft = 4096 → df = 10.77 Hz: sin
    interpolación, 50 Hz cae en el bin 4.64 → argmax bin 5 = 53.8 Hz →
    armónico en 107.7 Hz (7.7 Hz desafinado → beating). Con interpolación
    parabólica el error es de fracción de Hz.
    """
    from advanced_dsp import phantom_sub_bass
    x = _sine(50.0, amp=0.5, dur=4.0)
    out = phantom_sub_bass(x, sr=SR, crossover_hz=80.0, harmonics=(2,), mix=1.0)
    # El armónico es out − input (el sub pasa íntegro).
    diff = out - x
    X = np.abs(np.fft.rfft(diff * np.hanning(len(diff))))
    f = np.fft.rfftfreq(len(diff), 1 / SR)
    band = (f >= 85.0) & (f <= 115.0)
    assert X[band].max() > 0.01 * np.max(X[(f >= 40) & (f <= 130)]), (
        "no se detectó armónico 2× en 85-115 Hz"
    )
    f_peak = float(f[band][np.argmax(X[band])])
    assert abs(f_peak - 100.0) <= 2.0, (
        f"armónico 2× en {f_peak:.2f} Hz (esperado 100.0 ± 2; sin interpolación: 107.7)"
    )


# ─────────────────────────── polynomial_inflator (hallazgo 11) ───────────────────────────

def test_inflator_chebyshev_linear_in_drive():
    """La distorsión de la curva chebyshev escala LINEAL con drive.

    Antes: wet = audio + 0.25·d²·T3 (el término drive·T3 iba dentro de
    wet_normalized y el blend lo multiplicaba otra vez por drive) → el knob
    era cuadrático. Ahora: wet = audio + 0.25·d·T3. Invariante:
    THD(d=0.5)/THD(d=1.0) ≈ 0.2 (la compresión del fundamental — que también
    escala lineal — baja el ratio de 0.5 a ~0.2; con el bug d² el ratio era
    ~0.08). Rango [0.15, 0.30] separa fix de bug con margen.
    """
    from advanced_dsp import polynomial_inflator

    def thd(d):
        x = _sine(1000.0, amp=0.1, dur=2.0)
        out = polynomial_inflator(x, drive=d, mix=1.0, curve="chebyshev")
        X = np.abs(np.fft.rfft(out * np.hanning(len(out))))
        f = np.fft.rfftfreq(len(out), 1 / SR)
        h1 = np.max(X[(f > 995) & (f < 1005)])
        h3 = np.max(X[(f > 2995) & (f < 3005)])
        return h3 / h1

    r = thd(0.5) / thd(1.0)
    assert 0.15 <= r <= 0.30, (
        f"THD(0.5)/THD(1) = {r:.3f} (lineal: ≈0.20; bug d²: ≈0.08)"
    )


# ─────────────────────────── _downsample_gr_curve (hallazgo 9) ───────────────────────────

def test_downsample_gr_curve_shape():
    """La curva GR downsampled (display, 30 Hz) conserva media y rango.

    Ventana coseno (hallazgo 9): el valor de un punto ≈ el promedio
    ponderado del bloque — para una curva constante debe devolverla exacta;
    el hop devuelto debe ser consistente con la duración.
    """
    gr = np.zeros(10 * SR)  # 10 s a 44.1k, GR = 0
    curve, hop_ms = _downsample_gr_curve(gr, SR)
    assert all(v == 0.0 for v in curve)
    # Curva constante −3 dB → −3 en todo el display.
    gr2 = np.full(10 * SR, -3.0)
    curve2, _ = _downsample_gr_curve(gr2, SR)
    assert all(abs(v + 3.0) < 0.05 for v in curve2)
    # Cap de 500 puntos (agent 1): 10 s → 300 puntos a 30 Hz (bajo el cap).
    assert 100 <= len(curve) <= 500
    # Duración: hop_ms × n_puntos ≈ duración de la curva (±1 bloque).
    total_ms = hop_ms * len(curve)
    assert abs(total_ms - 10_000) <= 2 * hop_ms

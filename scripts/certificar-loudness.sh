#!/usr/bin/env bash
# certificar-loudness.sh — Normaliza un WAV a un target de loudness EBU R128
# en dos pasadas (medir -> aplicar ganancia lineal) con alimiter de seguridad.
#
# Uso: scripts/certificar-loudness.sh <entrada.wav> <target> [salida.wav]
# Targets (integrated LUFS / true peak dBTP):
#   spotify   -14 / -2      streaming  (alias de spotify)
#   apple     -16 / -1      Apple Music / podcasts
#   podcast   -16 / -1
#   ebu       -23 / -1      broadcast EBU R128 (alias: broadcast)
#   atsc      -24 / -2      ATSC A/85
#   acx       -19 / -3      audiobooks ACX
# Sin salida: <entrada>_certificado-<target>.wav junto a la entrada.
# loudnorm NO es un limiter: por eso la segunda pasada encadena alimiter
# con limit = amplitud lineal del TP objetivo.
set -euo pipefail

die() { echo "error: $*" >&2; exit 1; }
command -v ffmpeg >/dev/null 2>&1 || die "ffmpeg no está en PATH"
command -v python3 >/dev/null 2>&1 || die "python3 no está en PATH (lo usa el parser del JSON de medición)"

[ $# -ge 2 ] || { echo "uso: $0 <entrada.wav> <target> [salida.wav]" >&2; exit 2; }
INPUT="$1"; TARGET="$2"
[ -f "$INPUT" ] || die "no existe la entrada: $INPUT"

case "$TARGET" in
  spotify|streaming) I=-14; TP=-2 ;;
  apple|podcast)     I=-16; TP=-1 ;;
  ebu|broadcast)     I=-23; TP=-1 ;;
  atsc)              I=-24; TP=-2 ;;
  acx)               I=-19; TP=-3 ;;
  *) echo "target desconocido: $TARGET (spotify|apple|podcast|ebu|atsc|acx)" >&2; exit 2 ;;
esac
LRA=11

if [ $# -ge 3 ]; then
  OUTPUT="$3"
else
  OUTPUT="${INPUT%.*}_certificado-${TARGET}.wav"
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

measure() { # $1=archivo -> imprime "I=<...> TP=<...>" via stdout del parser
  ffmpeg -hide_banner -i "$1" -vn -af "loudnorm=I=${I}:TP=${TP}:LRA=${LRA}:print_format=json" -f null - 2>"$TMP/medir.log"
  python3 - "$TMP/medir.log" <<'PY'
import json, sys
txt = open(sys.argv[1]).read()
start = txt.rfind("{")
# el bloque JSON de loudnorm es el ultimo {...} del log
depth = 0; end = None
for i in range(start, len(txt)):
    if txt[i] == "{": depth += 1
    elif txt[i] == "}":
        depth -= 1
        if depth == 0: end = i; break
d = json.loads(txt[start:end+1])
print(f"{d['input_i']} {d['input_tp']} {d['input_lra']} {d['input_thresh']} {d['target_offset']}")
PY
}

read -r MI MTP MLRA MTH MOFF <<<"$(measure "$INPUT")"
[ "$MI" != "-inf" ] || die "la entrada no tiene señal audible (I=-inf)"
echo "antes:    integrated=${MI} LUFS  true_peak=${MTP} dBTP  (target ${I} LUFS / ${TP} dBTP)"

LIMIT="$(python3 -c 'import sys; print(10 ** (float(sys.argv[1]) / 20))' "$TP")"
ffmpeg -hide_banner -y -i "$INPUT" -vn \
  -af "loudnorm=I=${I}:TP=${TP}:LRA=${LRA}:measured_I=${MI}:measured_TP=${MTP}:measured_LRA=${MLRA}:measured_thresh=${MTH}:offset=${MOFF}:linear=true,alimiter=limit=${LIMIT}:level=false" \
  -c:a pcm_s24le "$OUTPUT" 2>"$TMP/pase2.log"

read -r OI OTP _ _ _ <<<"$(measure "$OUTPUT")"
echo "despues:  integrated=${OI} LUFS  true_peak=${OTP} dBTP"
echo "salida: $OUTPUT"

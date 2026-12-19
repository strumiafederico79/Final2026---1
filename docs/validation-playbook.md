# Playbook de validación manual (cambios críticos)

**Objetivo:** verificar en condiciones reales los fixes de las 3 auditorías (2026-12-19), no solo en tests. Ejecutar tras un deploy o un restart con código nuevo.

> Los comandos asumen el backend dev en `:8001`. Sin auth deshabilitada, primero hacer login y usar la cookie: `curl -s -c /tmp/cj -X POST localhost:8001/auth/login -H 'Content-Type: application/json' -d '{"email":"...","password":"..."}'` y luego `curl -s -b /tmp/cj ...`.

---

## 1. Recovery de arranque (auditoría lifecycle, F1-F5)

Preparar el escenario ANTES de arrancar el backend:

1. Simular corte sucio: dejar un job en `processing` en `backend/jobs.json` (o arrancar un render/master y `kill -9` del backend a mitad).
2. Dejar orphanes viejos: `ls backend/uploads/pitch_out_*` — anotar cuáles tienen mtime > 24 h.

Arrancar (`SKIP_APT=1 BACKEND_PORT=8001 FRONTEND_PORT=5174 ./start.sh start`) y validar:

- [ ] **Jobs atascados → failed**: `GET /jobs` — ningún job queda en `queued`/`processing` heredado del corte; los afectados están `failed` con nota de reinicio del servidor.
- [ ] **Registry de pitch-correct**: existe `backend/.pitch_jobs.json`; los jobs de pitch interrumpidos quedan en estado recuperable y sus outputs reconstruidos (o al menos el registry no se pierde entre reinicios).
- [ ] **Sweep de orphanes**: los `pitch_out_*` vencidos (> TTL) fueron borrados del arranque; quedan solo los frescos y los referenciados por el registry.
- [ ] **Idempotencia**: reiniciar de nuevo y verificar que el recovery no duplica notas de fallo ni borra archivos válidos.

## 2. Concurrencia de jobs (F-semaphore)

- [ ] Subir 4 masters casi simultáneos → `GET /jobs` muestra 2 `processing` y el resto `queued`.
- [ ] Configurable: `LGMDM_MAX_CONCURRENT_JOBS=3` en `backend/.env` + restart → 3 en paralelo.

## 3. Cancelación y podado (F2-F3)

- [ ] `POST /jobs/{id}/cancel` sobre un job en cola → pasa a `canceled`; repetir el POST → no rompe (idempotente).
- [ ] `DELETE /jobs/{id}` → el job desaparece de `GET /jobs`.
- [ ] Logs acotados: un job con cientos de eventos no supera 500 entradas en `jobs.json`.
- [ ] Podado: con >200 jobs terminales viejos, el arranque deja `jobs.json` en 200 máx y sin terminales > 7 días.

## 4. Limpieza garantizada de archivos servidos (F8)

- [ ] `GET /preview` (audio) y un `POST /dsp/*` con archivo de salida → tras la descarga el archivo ya no existe.
- [ ] **Disconnect a media descarga**: iniciar la descarga y abortar el curl (`curl ... -o file --max-time 1`) → el archivo se borra igual (verificar con `ls backend/renders/` a los pocos segundos).
- [ ] `cleanup_old()` horario: no deja archivos huérfanos > TTL en `uploads/`/`processed/`.

## 5. Teardown del pool de preview (F6)

- [ ] `./start.sh stop` → no quedan procesos `lgmdm-preview-worker-*` vivos (`pgrep -f lgmdm-preview-worker`).
- [ ] Cancel de un preview en curso → el worker muere y el siguiente render respawnea (ver logs `/tmp/lgmdm-preview.log`).

## 6. EQ IIR corregida (auditoría DSP, hallazgo 1)

Test automatizado: `backend/.venv/bin/python -m pytest backend/tests/test_dsp_invariants.py -q` (todo verde, incluido `test_eq_iir_matches_linear_phase`).

Verificación de extremo a extremo (opcional, con servidor vivo):

- [ ] Render de un master con el mismo preset antes/después del fix → el después suena consistentemente más claro en la banda ajustada (antes la ganancia se aplicaba al doble).
- [ ] Comparar la magnitud medida de un EQ peaking +3 dB @1 kHz en el output: pico ~3 dB, no ~6 dB.

## 7. Streaming con los fixes (F10 + agente 3)

- [ ] Abrir un preview WS, escucharlo completo sin cortes; cerrar la pestaña a mitad → en el log del backend no hay traceback de "send on closed socket" repetido.

## 8. Suite completa (siempre)

```bash
backend/.venv/bin/python -m pytest backend/tests -q   # 76+ tests, todo verde
```

---

## Registro de ejecuciones

| Fecha | Ejecutado por | Resultado | Notas |
|---|---|---|---|
| (pendiente primera ejecución) | | | |

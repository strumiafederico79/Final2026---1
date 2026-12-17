# AGENTS.md

Guía operativa para agentes en **LGMDM Studio**: backend FastAPI/uvicorn (`backend/`, :8000) + frontend Vite/TypeScript/CSS sin framework (`frontend/`, :5173). La documentación detallada (en español) está en `CLAUDE.md`; abajo lo imprescindible y lo fácil de romper.

## Comandos

```bash
./start.sh start|stop|restart|status|logs   # pidfiles en .run/; crea .venv, npm ci y backend/.env si faltan
./start.sh build                            # build frontend (ídem npm --prefix frontend run build)
cd backend && .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
npm --prefix frontend run dev               # vite; predev sincroniza public/css/base/
npm --prefix frontend run build             # tsc + vite build + gate de tokens + SRI/CSP en dist/*.html
```

Tests backend (pytest no está en `requirements.txt`; instalar `backend/requirements-dev.txt` una vez):

```bash
backend/.venv/bin/python -m pytest backend/tests -q
backend/.venv/bin/python -m pytest backend/tests/test_health.py -q              # un archivo
backend/.venv/bin/python -m pytest backend/tests -q -k reference                 # filtrado
```

- `backend/tests/conftest.py` fija **todo** el env antes de importar `app`/`auth` (`AUTH_DISABLED=0`, `TESTING=1`, dirs temporales) y hace reload de módulos; no importar `app` a nivel de test asumiendo defaults.
- Lint frontend: no hay; el `tsc` del build es el typecheck. Ruff está en `backend/pyproject.toml` (line-length 120, `E/F/W/I`) pero no en `requirements-dev`.
- Smoke E2E sin Playwright (API + Chromium headless por CDP): `node .claude/skills/run-lgmdm-studio/driver.mjs [--skip-api]`. Screenshots en `/tmp/lgmdm-shots/`, logs en `.run/`. Deja artefactos en `backend/library/_index.json` y `backend/preview/` — no commitear.
- Puertos: esta copia canónica usa 8000/5173. Otras copias bajo `/root/*` usan `BACKEND_PORT=8001+`/`FRONTEND_PORT=5174+` (ver `/root/PUERTOS.md`); chequear `ss -ltnp | grep -E ':(800|517)'` antes de levantar.

## Backend (FastAPI)

- `backend/app.py` ensambla routers-factory de `backend/routers/` (`create_*_router`). Los routers de audio reciben deps vía `_audio_router_dependencies = dict(globals())`: los imports de `app.py` que parecen sin uso **sí** se usan así (ignore F401 deliberado en `pyproject.toml`; no limpiarlos).
- Auth: login devuelve JWT en body y cookie HttpOnly (`SameSite=Lax`); el front solo guarda el perfil en `sessionStorage`, nunca el token. Rate-limit 5/min/IP. **`AUTH_DISABLED` default en código es `"1"`** (`backend/auth.py`) → sin `AUTH_DISABLED=0` en `backend/.env` no hay gate de login. Usuarios en `backend/users_db.json` (`admin|user`, `approved|pending|rejected`); admin seed desde `ADMIN_EMAIL`/`ADMIN_PASSWORD`.
- Jobs async de mastering/reference en `job_service.py`/`job_store.py`/`job_runners.py` con polling; preview en vivo por endpoints sincrónicos de `routers/preview.py`.
- WebSockets: `/ws/ref-stream` (ticket JWT en subprotocol `lgmdm-ws-ticket`), `/ws/dashboard`, `/ws/mix-stream`, `/ws/master-stream` (**backend-only por diseño**, sin consumer en frontend; no agregarlo sin decisión explícita).
- DSP: núcleo en `backend/mastering.py` (396KB, cadena completa); también `stem_separation.py`, `pitch_correction.py`, `codec_simulator.py`, `advanced_dsp.py`, `ai_assistant.py` (Gemini vía `GEMINI_API_KEY`/`AI_ASSISTANT_MODEL`, fallback heurístico silencioso). `GET /health` sin auth; registro de rutas públicas/privadas en `routers/info.py`.

## Frontend (Vite + TS, sin framework)

- Multi-entry (`index.html` consola, `login.html`); entrypoints en `frontend/src/entrypoints/`. Estado global en `window.LGMDM`, accedido solo vía `lgmdm()` (`core/lgmdm.ts`); cada módulo `core/*` monta su slice al importar y el orden de imports importa (`compat` primero).
- **CSS fuera de `src/`**: `frontend/css/`, importado en cascada estricta `reset → themes-professional → layout-shell → components → skin → widgets → responsive`. `responsive.css` va último a propósito (sus `@media` deben ganar a igual especificidad). El skin prevalece por orden de carga, no por `!important` (no reintroducir la guerra de `!important` retirada en la auditoría 2026-12).
- **`tokens.css`/`themes.css`**: fuente única en `frontend/css/base/`; las copias `frontend/public/css/base/` son generadas por `frontend/scripts/sync-public-css.mjs` (predev/prebuild/start.sh) y están ignoradas por git. Editar siempre `css/base/`, nunca la copia. Se sirven por `<link>` verbatim porque el minificador descartaba definiciones `:root`; el build tiene gate por `--canvas-md:`/`--text-2xs:`.
- **Fragmento lazy crítico**: markup Cadena/Salida (~55KB) vive en `frontend/src/data/cadena-html.ts` y lo inyecta `features/workspace/cadena-fragment.ts` en idle o `ensureCadenaFragment()`. Esos IDs **no existen al boot**: nada de `getElementById`/`querySelectorAll` top-level sobre ellos; bindear en `lgmdm:cadena-injected` o chequear `isCadenaInjected()`/guards `dataset.*Bound`. Sliders por delegación (un listener `input` en `document`). Si aparecen cientos de `[params] control faltante`/`[dom] #… not found`, se está colectando antes de la inyección.
- **Lazy**: premium suite + 14 widgets por `import()` al hover/focus/click de `#btnOpenPremiumSuite`; insert-rack eager; mixer lazy por tab. No volver eager sin medir el chunk inicial.
- Parámetros: `sliders-ui.ts` registro id→badge; `features/canvas/params-builder.ts` colecta leyendo DOM por id (`softEl`) y expone `window.applyPresetToUI()` (usado por IA/presets/undo). Los rangos cuantizan al `step` del slider (ej. ratio 0.5): asertar valor post-step.
- API base (`core/api-config.ts`): en localhost llama directo a `:8000` (requiere `CORS_ORIGINS` con orígenes :5173 en `backend/.env`); desde la IP del host usa mismo-origen `/api` por proxy de Vite. `vite.config.ts` en dev usa `Cache-Control: no-store` a propósito (no quitar) y target `VITE_BACKEND_TARGET` o `http://127.0.0.1:8000`.
- Temas: `data-theme` = `dark` (default), `light`, `neon-tokyo`, `acid-terminal`, `synth-sunset`; switcher `features/theme/switcher.ts` (`#theme-switcher-btn`/`Ctrl+T`, persiste `lgmdm-theme` en localStorage, solo consola). El skin no tiene reglas `data-theme`; los tokens `--pir-*` del insert-rack NO se mapean a `--ui-*` (defer deliberado de diseño).

## Build y datos: no romper

- `frontend/dist/` está en `.gitignore` salvo archivos trackeados (`index.html`, `login.html`, `favicon.svg`, que llevan hashes/SRI): tras `npm run build`, commitear los regenerados.
- No commitear ni borrar sin orden explícita: `backend/processed/`, `backend/library/` (+`_index.json`), `backend/uploads/`, `backend/users_db.json`, `backend/.env`, `data/`, `.run/`.
- Backend caído → el front speamea 500 en `/api/*` (proxy Vite `ECONNREFUSED`) y `.run/backend.log` se corta sin traceback; diagnosticar con `./start.sh status` + puertos.
- Drivers/automatización: login handlers se bindean al importar el entrypoint → esperar ~2s tras ver `#login-btn`. Chromium del driver es CDP directo (cero deps npm), no instalar Playwright; perfil bloqueado → matar solo el proceso con `--remote-debugging-port=9222`.
- Gemini: `gemini-2.5-flash` está muerto (404); usar `AI_ASSISTANT_MODEL=gemini-3.5-flash` o el default vigente en `.env`. Fallos de IA caen a fallback heurístico silencioso.

## Referencias

`CLAUDE.md` (detalle completo), `DEPLOY_UBUNTU.md`, `reporte.md`, `reporte-auditoria-codigo.md`, `.claude/skills/run-lgmdm-studio/SKILL.md` (driver/smoke). Remoto `origin`: `https://github.com/strumiafederico79/Final2026---1.git` (las URLs sin el `1` final son viejas).

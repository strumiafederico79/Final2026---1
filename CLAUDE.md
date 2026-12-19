# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Qué es este repo

LGMDM Studio: consola de mastering de audio. Backend FastAPI/uvicorn en `:8000` que sirve la API y el procesamiento DSP; frontend Vite + TypeScript + CSS en `:5173` (dev). La copia canónica de trabajo es `/root/edit/Final2026---`; hay otras copias bajo `/root/` (`master/`, `Final2026---/`, `lgmdm-studio/`) que **no** se actualizan desde acá (ver convención de puertos).

Remoto definitivo (`origin`): `https://github.com/strumiafederico79/Final2026---1.git` — `start.sh` (`REPO_URL`) y `DEPLOY_UBUNTU.md` ya apuntan ahí; cualquier otra URL `github.com/strumiafederico79/...` sin el `1` final está vieja.

## Comandos

Levantar / administrar (pidfiles en `.run/`; `stop` solo mata los procesos de sus pidfiles):

```bash
./start.sh start        # crea .venv si falta, npm ci si hace falta, backend/.env si falta
./start.sh stop         # apagar todo
./start.sh restart      # menú numérico: 1 start, 2 restart, 3 stop, 4 status, 5 logs, 6 install, 7 build, 8 tools
./start.sh status       # estado de backend/frontend según pidfiles
./start.sh logs         # .run/backend.log + .run/frontend.log
studio start|stop|restart|status|logs   # idem, si se instaló el comando global (install-global)
```

Puertos por env: `BACKEND_PORT` (default canónico 8000), `FRONTEND_PORT` (5173). La URL para el navegador la imprime `start.sh` (IP de host en `:5173`).

Desarrollo directo:

```bash
cd backend && .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8000
npm --prefix frontend run dev        # vite; predev sincroniza public/css/base/
npm --prefix frontend run build      # tsc + vite build + gate de tokens en dist + SRI/CSP en dist/*.html
```

Tests (backend; pytest **no** viene en `requirements.txt`, se instala aparte):

```bash
backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt   # una vez
backend/.venv/bin/python -m pytest backend/tests -q                       # suite completa
```

Lint: no hay script de lint de frontend (el `tsc` del build es el typecheck). Ruff está configurado en `backend/pyproject.toml` (`E/F/W/I`, line-length 120) pero no viene en `requirements-dev`; instalarlo aparte para correr `ruff check backend`.

Smoke E2E (camino verificado, sin Playwright): el driver de la skill `run-lgmdm-studio` levanta servers si hace falta, prueba la API (login, dashboard, reference sync) y maneja Chromium headless por CDP hasta la consola:

```bash
node .claude/skills/run-lgmdm-studio/driver.mjs            # API + navegador
node .claude/skills/run-lgmdm-studio/driver.mjs --skip-api # solo navegador (login -> consola -> probe de sliders)
```

Artefactos: screenshots en `/tmp/lgmdm-shots/` (`01-login.png`, `02-console.png`), logs en `.run/`. El reporte final incluye `browser exceptions` y `console errors` — en sano son 0. Ojo: el smoke deja artefactos en `backend/library/` (`_index.json` modificado, wav generado) y `backend/preview/`; no commitearlos.

## Convención de puertos en esta máquina

Definida en `/root/PUERTOS.md`. Solo la copia canónica `/root/edit/*` usa **8000 (backend)** y **5173 (frontend)**. Cualquier otra copia bajo `/root/*` se levanta con `BACKEND_PORT=8001+` / `FRONTEND_PORT=5174+` (master=8001/5174, `/root/Final2026---`=8002/5175, lgmdm-studio=8003/5176). Antes de levantar: `ss -ltnp | grep -E ':(800|517)'`.

## Arquitectura — backend (FastAPI)

- `backend/app.py` ensambla la app con routers-factory en `backend/routers/` (`create_*_router`). Los routers de audio (stems, mastering, mixer, streaming, advanced_dsp) reciben dependencias inyectadas vía `_audio_router_dependencies = dict(globals())`: imports en `app.py` que parecen no usarse en el archivo **sí** se usan vía ese dict (hay un ignore de Ruff F401 hecho a propósito; no limpiarlos).
- Casi todos los routers HTTP cuelgan de `get_current_user`.
- **Auth**: login devuelve JWT en body **y** cookie HttpOnly (`SameSite=Lax`, `Secure` según `X-Forwarded-Proto`); el frontend solo guarda el perfil en `sessionStorage`, nunca el token. Rate-limit de login: 5/min por IP (slowapi). Detalle crítico: `AUTH_DISABLED` default es **`"1"`** en código (`backend/auth.py:225`) — con eso el login está desactivado y todo request es admin local. El `.env` local lo pone en `0` para que exista gate de login; sin esa línea en `backend/.env` el login "no funciona" (nunca pide credenciales). Usuarios en `backend/users_db.json` (ignorado por git): rol `admin|user` + estado `approved|pending|rejected`; el admin se siembra desde `ADMIN_EMAIL`/`ADMIN_PASSWORD`.
- **Jobs**: mastering/reference corren como jobs async (`job_service.py`, `job_store.py`, `job_runners.py`) con polling desde el front; el preview en vivo usa endpoints sincrónicos de `routers/preview.py`.
- **WebSockets**: `/ws/ref-stream` (reference matching, ticket en subprotocol `lgmdm-ws-ticket`), `/ws/dashboard`, `/ws/mix-stream`, y `/ws/master-stream` que es **backend-only por diseño** (sin consumer en el frontend; el preview en vivo va por `/preview` + polling). No agregar consumer para master-stream sin decisión explícita.
- **DSP**: el núcleo es `backend/mastering.py` (cadena completa: EQ, dinámica, M/S, multibanda, saturación, limiter…), alimentado por los parámetros que el front colecta del DOM. `stem_separation.py` (Demucs/RoFormer), `pitch_correction.py`, `codec_simulator.py`, `advanced_dsp.py`, `ai_assistant.py` (Gemini vía `GEMINI_API_KEY`/`AI_ASSISTANT_MODEL`, con fallback heurístico silencioso si el modelo falla).
- Salud: `GET /health` sin auth. El registro de rutas públicas/privadas vive en `routers/info.py`.

## Arquitectura — frontend (Vite + TS, sin framework)

- Multi-entry Vite (`index.html` consola + `login.html`); entrypoints en `frontend/src/entrypoints/`. Todo el estado compartido cuelga del namespace global `window.LGMDM`, accedido solo vía el accesor `lgmdm()` de `core/lgmdm.ts`; cada módulo `core/*` monta su slice al importar (orden de imports = orden de montaje: `compat` debe cargar primero — muestra el wall si el navegador es viejo).
- **El CSS no está en `src/`**: vive en `frontend/css/` y cada entrypoint lo importa en cascada estricta: `reset → themes-professional → layout-shell → componentes → skin → widgets → responsive`. **`responsive.css` va último a propósito**: sus `@media` deben ganar a igual especificidad; si se mueve arriba, el mobile vuelve a romperse en silencio. No reintroducir la guerra de `!important` (se retiraron ~2.700 del skin/header en la auditoría 2026-12; el skin prevalece por orden de carga, no por importancia).
- **`tokens.css`/`themes.css` no se importan por TS**: se sirven verbatim por `<link>` desde `frontend/public/css/base/`. La fuente única es `frontend/css/base/`; las copias en `public/` son **generadas** por `scripts/sync-public-css.mjs` (corre en `predev`/`prebuild` de npm y en `start.sh` antes de Vite) y están ignoradas por git: editar siempre la fuente en `css/base/`, nunca la copia. El build tiene un gate que greppea que `--canvas-md:`/`--text-2xs:` existan en el dist (el minificador puede descartar definiciones `:root` no usadas en el mismo archivo).
- **Fragmentos lazy (timing crítico)**: el markup de Cadena/Salida (~55KB) no está en `index.html`; vive en `frontend/src/data/cadena-html.ts` y lo inyecta `features/workspace/cadena-fragment.ts` en idle (≤2s) o vía `ensureCadenaFragment()`. Esos elementos **no existen al boot**: nada de `getElementById`/`querySelectorAll` top-level sobre IDs del fragmento — bindear al recibir `lgmdm:cadena-injected` (patrón ya usado en sliders-ui, mastering-actions, eq-waveform) o con guardas `dataset.*Bound`. Los sliders se salvan por delegación (un solo listener `input` en `document`).
- **Lazy también**: premium suite + 14 widgets se cargan con `import()` diferido al hover/focus/click de `#btnOpenPremiumSuite`; el insert-rack queda eager (visible por default); el mixer es de carga diferida por tab. No volver eager lo diferido sin medir el chunk inicial.
- **Parámetros**: `sliders-ui.ts` mantiene el registro id→badge con delegación; `params-builder.ts` colecta leyendo el DOM fresco por id (`softEl`: un control faltante omite ese campo con warning único — tras la inyección, faltante = bug real) y expone `applyPresetToUI()` en `window` (camino inverso usado por IA/presets).
- **API base** (`core/api-config.ts`): en localhost llama directo a `:8000` (necesita CORS con orígenes `:5173` en `backend/.env`); desde la IP del host usa mismo-origen `/api` vía proxy de Vite (sin CORS). El login en localhost sin `CORS_ORIGINS` correcto falla con "No se pudo conectar con el servidor".
- **Temas**: 5 valores de `data-theme` definidos en `css/base/themes-professional.css` — `dark` (default), `light`, `neon-tokyo`, `acid-terminal`, `synth-sunset`. El switcher (`features/theme/switcher.ts`) cicla en ese orden desde el botón `#theme-switcher-btn` (arriba a la derecha de la consola, dice **TEMA**) o `Ctrl+T`, persiste en `localStorage` (`lgmdm-theme`) y despacha `themechange`. Solo existe en la consola, no en el login. El skin (`css/skin/`) no tiene reglas `data-theme`: repinta con hex propios, así que entre temas cambian acentos/bordes/textos pero buena parte de los paneles mantiene aspecto oscuro. **DEFER (auditoría 2026-12, pendiente de decisión de diseño): los tokens `--pir-*` del insert-rack (`css/widgets/pro-insert-rack.css`) NO se mapean a `--ui-*` a propósito** — el tema default (neon-tokyo) tiene `--ui-accent` magenta, no cyan, y hay ~15 `rgba(125,232,255,…)` duros; un mapeo solo de tokens sería parcial/inconsistente. Si se decide mapear, hacerlo completo (tokens + hex) como cambio de diseño explícito.
- **Caché dev desactivada**: `server.headers: Cache-Control: no-store` en `vite.config.ts` — cada carga trae el código actual; no quitarlo (el síntoma era “se ve igual” tras cambios de CSS).

## Gotchas verificados

- **Backend caído** → el navegador speamea 500 en cada `/api/*` (proxy de Vite a `:8000` sin listener) y el log de backend simplemente se corta. Diagnóstico: `studio status` + puertos con `ss -ltnp`.
- **Puerto ocupado**: `start.sh` muere si `:8000`/`:5173` está tomado por un proceso ajeno a sus pidfiles; liberar el puerto o usar `BACKEND_PORT`/`FRONTEND_PORT` libres (convención arriba).
- **Login handlers**: se bindean al importar el entrypoint (scripts diferidos); en automatización esperar ~2s tras ver el botón antes de clickear.
- **Rangos con `step`**: `applyPresetToUI` y compañía quedan cuantizados al step del slider (ej. ratio step 0.5): asertar el valor post-step, no el seteado.
- **Chromium del driver**: usar el driver de la skill (CDP directo, cero deps npm) en vez de instalar Playwright. Si el perfil quedó bloqueado por un Chromium huérfano, matar solo el proceso con `--remote-debugging-port=9222`.
- **`dist/`**: `frontend/dist/` está ignorada salvo `index.html`/`login.html`, que están trackeados a propósito (las URLs de assets llevan hash+SRI): después de un `npm run build`, commitear el `dist/*.html` regenerado.
- **Datos runtime que no se commitean ni se borran sin orden explícita**: `backend/processed/` (salidas WAV), `backend/library/` (+`_index.json`, tracks del usuario — ojo, los artefactos del driver tocan `_index.json`), `backend/uploads/`, `backend/users_db.json`, `backend/.env`, `data/`.
- **344/300**: si la consola muestra cientos de `[params] control faltante` / `[dom] #… not found`, alguien está colectando antes de la inyección del fragmento — el guard correcto es `isCadenaInjected()` + evento `lgmdm:cadena-injected`, no listeners top-level.

## Docs del repo

`DEPLOY_UBUNTU.md` (setup Ubuntu/guia de lanzamiento), `reporte.md` y `reporte-auditoria-codigo.md` (informes de auditoría), `.claude/skills/run-lgmdm-studio/` (skill con el driver de smoke — leer su `SKILL.md` antes de correr la app). La convención de puertos de esta máquina vive fuera del repo en `/root/PUERTOS.md`.

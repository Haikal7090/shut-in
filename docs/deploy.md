# Deploy SHUT-IN

The public demo has two parts, and neither needs an install or a login:

- **Backend:** one container built from `api/Dockerfile` (FastAPI, The Medium and the in-process
  MCP server, with `config/` and the processed demo slices from `data/processed/` baked in). Any
  free-tier container host that builds a Dockerfile and sets `$PORT` works.
- **Frontend:** the static build of `web/` (`web/dist/`) on a static host. The API URL is fixed
  at build time by `VITE_API_BASE_URL`.

Deploy in this order: the backend first (you need its URL), then the frontend, then add the
frontend's origin to the backend's `SHUTIN_CORS_ORIGINS`.

## One-click on Render (both parts)

`render.yaml` at the repository root is a Render Blueprint for the backend container
(`shutin-api`) and the static frontend (`shutin-web`). It has not been run on Render yet, so check
the result with section 3.

1. In the Render dashboard choose **New > Blueprint** and select this GitHub repository.
2. Render asks for `VITE_API_BASE_URL`. Enter the backend's public URL, which is
   `https://<service-name>.onrender.com` and normally `https://shutin-api.onrender.com`. If Render
   adds a suffix because the name is taken, copy the real URL from the `shutin-api` page.
3. Deploy. If you entered a wrong URL, fix `VITE_API_BASE_URL` on `shutin-web` and trigger a
   rebuild: Vite reads it at build time.
4. The demo link is the `shutin-web` URL. The backend sets `SHUTIN_CORS_ORIGINS=*`, so no CORS
   step is needed.

The free backend sleeps when idle. Open `<backend>/health` before judging.

## 1. Backend container

### Build and run locally

Run from the repository root. The build context must be the root, because the image copies
`core/`, `mcp_server/`, `agent/`, `api/`, `config/` and `data/processed/`. The root
`.dockerignore` is an allow-list, so `.git`, `.venv`, `node_modules`, `web/`, tests and raw data
never reach the build.

```sh
docker build -f api/Dockerfile -t shutin-api .
docker run --rm -p 8000:8000 shutin-api
curl http://localhost:8000/health
```

`/health` answers `{"status":"ok","stages":[1,2,3]}` once the three stages are loaded (a few
seconds after start). Before that the server is not listening yet, and in degraded mode (an invalid
`config/stress_state.yaml`) it answers 503 with the offending key.

The image is `python:3.11-slim` with the four SHUT-IN packages installed non-editable, runs as an
unprivileged user (`shutin`, uid 10001), runs one uvicorn worker on `$PORT`, and has a Docker
`HEALTHCHECK` on `/health`.

### Environment variables

| Variable | Value in the image | Set it to |
|---|---|---|
| `PORT` | `8000` | Usually set by the host. The server listens on `0.0.0.0:$PORT`. |
| `SHUTIN_CORS_ORIGINS` | unset (local Vite dev origins only) | The static site's origin, e.g. `https://shut-in.example.app` (scheme and host, no path, no trailing slash). Separate several origins with commas. `*` allows any origin; that is acceptable for this public, read-only API because credentials are never allowed. |
| `SHUTIN_CONFIG_DIR` | `/app/config` | Leave as is, unless you mount your own config. |
| `SHUTIN_DATA_DIR` | `/app/data/processed` | Leave as is, unless you mount your own slices. |

The two directory variables must stay absolute: with a non-editable install the packages live in
`site-packages`, so the repo-relative defaults in `api/shutin_api/settings.py` do not apply.

No secret is needed. `config/app.yaml` sets `medium.llm_provider: "none"`, so The Medium runs on
its rule-based fallback.

### Host settings

On the container host, create a web service from this repository with:

- **Dockerfile path:** `api/Dockerfile`; **build context / root directory:** the repository root.
- **Port:** the host's `$PORT`, or `8000` if the host asks for a fixed internal port.
- **Health check path:** `/health`.
- **Instances and memory:** one instance is enough. Each instance (and each uvicorn worker) holds
  every stage in memory: about 260 MB resident after startup and a first Stage 3 bundle request
  (measured with a non-editable install on Python 3.13). A 512 MB free-tier instance fits.
- **Access:** public, with no authentication in front of it.

Free tiers that put idle services to sleep make the first request after a pause wait for the
container to start and load the stages. Open `/health` once before a demo or a judging session.

## 2. Frontend static site

### Build

`VITE_API_BASE_URL` is read when Vite builds, so set it before building, and rebuild after you
change it. See `web/.env.example`.

```sh
cd web
npm ci
VITE_API_BASE_URL=https://<your-backend-host> npm run build   # output: web/dist/
```

On Windows PowerShell, set it first with `$env:VITE_API_BASE_URL = "https://<your-backend-host>"`,
or copy `web/.env.example` to `web/.env` (git-ignored) and edit it.

### Static host

Every host below uses the project directory `web`, the build command `npm run build`, the
output directory `dist`, Node 22 (`package.json` needs `^20.19.0 || >=22.12.0`), and
`VITE_API_BASE_URL` in the build environment. The app has a single page, so the SPA fallback
(any unknown path serves `index.html`) only matters for deep links and reloads, but it is set up
for each host:

| Host | Settings | SPA fallback |
|---|---|---|
| Netlify | Base directory `web`; the rest comes from `web/netlify.toml` (build command, publish directory, `NODE_VERSION`) | `web/netlify.toml`: `/*` rewrites to `/index.html` (status 200) |
| Vercel | Root Directory `web`; `web/vercel.json` sets the Vite build and output directory | `web/vercel.json`: every path rewrites to `/index.html`; existing files are served first |
| Cloudflare Pages | Root directory `web`, build command `npm run build`, output `dist`, variable `NODE_VERSION=22` | Built in: Pages serves `index.html` when no file matches and the build has no top-level `404.html`. No file needed. |

There is deliberately no `web/public/_redirects`: Cloudflare Pages reports the usual
`/* /index.html 200` rule as an infinite loop and ignores it, and Netlify gets the same rule from
`netlify.toml`.

Keep the site public. Do not turn on password protection or site-wide authentication. On Vercel,
the default deployment protection can require a Vercel login on preview URLs, so give judges the
production URL.

## 3. Check the deployment

1. `curl https://<your-backend-host>/health` returns `"status":"ok"` with stages 1, 2 and 3.
2. CORS: `curl -i -H "Origin: https://<your-static-site>" https://<your-backend-host>/stages`
   shows `access-control-allow-origin: https://<your-static-site>`. If the header is missing,
   fix `SHUTIN_CORS_ORIGINS` and restart the backend.
3. Open the static site in a private window: it loads with no login and opens on Stage 3, paused
   at the demo start (Requirement 10.1). The browser console shows no CORS or mixed-content errors
   (both sites must use `https`).

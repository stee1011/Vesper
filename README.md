# Vesper

Vesper is a full-stack AI chat workstation built with React, TypeScript, FastAPI, SQLite, and NVIDIA hosted inference.

## Product tour screenshots

These screenshots were captured from the local application with synthetic demo data. They do not include saved credentials or real conversation content.

<table>
  <tr>
    <td><strong>Landing page</strong><br><img src="./docs/screenshots/01-landing.png" width="480" alt="Vesper landing page with its 3D hero" /></td>
    <td><strong>Product capabilities</strong><br><img src="./docs/screenshots/02-capabilities.png" width="480" alt="Vesper capabilities section" /></td>
  </tr>
  <tr>
    <td><strong>Account creation</strong><br><img src="./docs/screenshots/03-create-account.png" width="480" alt="Create a Vesper account dialog" /></td>
    <td><strong>Chat workspace</strong><br><img src="./docs/screenshots/04-workspace.png" width="480" alt="Vesper signed-in chat workspace" /></td>
  </tr>
  <tr>
    <td><strong>Model picker</strong><br><img src="./docs/screenshots/05-model-picker.png" width="480" alt="Model selection menu in the chat composer" /></td>
    <td><strong>Attachments</strong><br><img src="./docs/screenshots/06-attachments.png" width="480" alt="Supported attachment types in the composer" /></td>
  </tr>
  <tr>
    <td><strong>Dark appearance</strong><br><img src="./docs/screenshots/07-dark-theme.png" width="480" alt="Vesper workspace using the dark theme" /></td>
    <td><strong>Browser and saved-login controls</strong><br><img src="./docs/screenshots/08-browser-controls.png" width="480" alt="Browser mode and per-message saved-login consent controls" /></td>
  </tr>
  <tr>
    <td><strong>Approved local origins</strong><br><img src="./docs/screenshots/09-browser-settings.png" width="480" alt="Settings showing an approved localhost origin" /></td>
    <td><strong>Saved site credentials</strong><br><img src="./docs/screenshots/10-saved-credentials.png" width="480" alt="Saved site credential form with empty fields" /></td>
  </tr>
</table>

## Requirements

- Python 3.10 or newer
- Node.js 20.19 or newer (or 22.12 or newer) and npm
- An NVIDIA API key for model inference
- Docker Engine or Docker Desktop, running and accessible to the backend

## Run the full application with Docker Compose

Docker Compose is the recommended way to run Vesper. It builds the FastAPI backend, production React/Nginx frontend, isolated Python kernel image, Playwright browser worker, LibreOffice document worker, and headless QGIS map worker.

### Install Docker for your platform

- **Linux:** Install Docker Engine and the Compose plugin for your distribution using the [Docker Engine guide](https://docs.docker.com/engine/install/) and [Compose plugin guide](https://docs.docker.com/compose/install/linux/). Confirm `docker compose version` works.
- **Windows:** Install and start [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) with its WSL 2 engine enabled. Compose commands below work in PowerShell.
- **WSL 2:** Either use Docker Desktop's [WSL integration](https://docs.docker.com/desktop/features/wsl/) and enable your Ubuntu distribution in Docker Desktop settings, or install Docker Engine inside WSL. With a native WSL engine, run Docker commands in that same distribution and enable/start the service with `sudo systemctl enable --now docker`. Do not mix a Windows-hosted backend with a Docker socket that exists only inside WSL.

### Configure and start

Create `backend/.env` from the example without overwriting an existing file, then set `NVIDIA_API_KEY` or `NEMOTRON_API_KEY`, a strong `JWT_SECRET`, `DEVELOPER_EMAIL`, and a unique random `BROWSER_WORKER_TOKEN` (for example, generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Set persistent `MODEL_KEY_ENCRYPTION_KEY` and `BROWSER_CREDENTIAL_ENCRYPTION_KEY` values before saving provider keys or browser credentials; changing either key later makes values encrypted with it unreadable. A Fernet key can be generated with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep `.env` private.

Linux or WSL 2 (Bash, from the repository root):

```bash
test -e backend/.env || cp backend/.env.example backend/.env
${EDITOR:-nano} backend/.env
docker compose up --build -d
curl -fsS http://localhost:5173/api/health
```

Windows (PowerShell, from the repository root):

```powershell
if (-not (Test-Path backend\.env)) { Copy-Item backend\.env.example backend\.env }
notepad backend\.env
docker compose up --build -d
(Invoke-WebRequest http://localhost:5173/api/health -UseBasicParsing).StatusCode
```

Open `http://localhost:5173`. Nginx serves the built React app and proxies API requests, streaming responses, and WebSockets to FastAPI. The SQLite database is persisted at `backend/data/vesper.db`; Python uploads remain in per-conversation Docker volumes.

With Docker Engine installed directly in WSL, the WSL distribution must remain running for its Docker daemon and containers to stay available. Closing the distro or running `wsl --shutdown` stops the local app; Docker Desktop with WSL integration is recommended if you want the engine to be managed independently of an interactive WSL session.

The backend container uses the Docker Engine socket to create isolated Python kernel containers and their private, network-disabled bridges. This grants the backend control over the local Docker Engine, so only run this Compose setup on a trusted machine and do not expose the Docker socket or Vesper to untrusted users. Kernel containers remain isolated from the internet; the backend joins each kernel's private bridge only to communicate with that kernel.

The Playwright browser worker runs in its own resource-limited container and keeps a separate browser context for each conversation. It can visit public HTTP(S) pages, click controls, fill fields, take screenshots, generate PDFs, and download a file when explicitly requested. Browser downloads are limited to 20 MB and saved in that conversation's Python upload volume; the returned `/uploads/...` path is available to Python and the terminal, and the chat provides a download button. Downloaded files are untrusted data and are never executed automatically. By default, private/local destinations are blocked. Users can approve exact `http://localhost:<port>` origins in Settings; those approvals do not allow other LAN, intranet, or private-network destinations. The Compose browser worker maps approved loopback origins to the host using `host.docker.internal`. The Python kernel has internet access disabled by default; the conversation owner can enable it from the Terminal tab, separately from browser origin approvals. WebSockets are disabled, and screenshots/PDFs have size limits. DNS is resolved again by Chromium after validation, so DNS rebinding remains a possible SSRF risk; this is not a hard network boundary. Keep Vesper on a trusted machine and use an egress proxy/network policy before exposing browser automation to untrusted users. The worker is reachable by the backend on the Compose network and is also bound to `127.0.0.1:8765` for local development. Website automation is not a security scanner and should only be used on sites you are authorized to interact with.

Saved website credentials are encrypted at rest with `BROWSER_CREDENTIAL_ENCRYPTION_KEY` (or a strong persistent `JWT_SECRET` when the dedicated key is unset). They are user-scoped, tied to one exact origin, and never included in model prompts or browser results. Add them in **Settings → Browser access**. Public credential origins must use HTTPS; local credentials may use an approved localhost origin over HTTP. For each login, explicitly request the login and enable **Saved login** for that message. The model can select a username/password field, but never receives the credential values. After filling credentials, page text is redacted and screenshots/PDFs are disabled for that browser session. Do not use saved logins for payments, purchases, or other sensitive actions.

To use it, sign in and click the **Browser** button beside the Python control in the composer before sending a website request. This explicitly routes the request through the isolated browser; public website requests can also be made directly in text. To access a local app, add its exact origin (for example, `http://localhost:5000`) under **Settings → Browser access**, save Settings, then request the page. To use a stored login, save it for that origin and enable **Saved login** on a message that explicitly asks Vesper to sign in. To analyze a dataset, ask Vesper to download it; the file appears in the chat and is available at its returned `/uploads/...` path in Python and the terminal. Browser steps and screenshots appear in the chat, and PDF actions provide a download.

Choose **Light** or **Dark** under **Settings → Appearance**; the preference is saved with the signed-in user's settings.

Useful commands (Linux, WSL, or PowerShell):

```text
docker compose ps
docker compose logs -f backend
docker compose down
```

`docker compose down` stops the services but preserves the database and kernel upload volumes. To use a different frontend port, set `VESPER_PORT` in the root Compose `.env` file and include that origin in `CORS_ORIGINS`.

Vesper's model settings default to **16,384 maximum tokens** and **medium reasoning effort**. The earlier 4,096-token settings limit rejected attempts to save a 16,384-token budget with HTTP 422, leaving the old smaller budget in place. Since reasoning consumes part of the output budget, short budgets could end with `finish_reason=length`. Live tests of the configured NVIDIA endpoint succeeded with 16,384 tokens and medium effort; the specific historical generic provider failure could not be reproduced. Provider HTTP statuses and request IDs are now logged to help diagnose future failures.

## Professional document generation and conversion

Use the paperclip menu in chat to attach DOCX, XLSX, PPTX, or PDF files, then ask Vesper to convert them. Office files can be exported to PDF; PDF-to-DOCX is best-effort and may lose layout and formatting. Vesper can also generate professionally formatted DOCX, XLSX, PPTX, and PDF files from the conversation, with downloadable artifacts shown in expandable chat cards.

Uploads are limited to 20 MB per file, four files and 40 MB per message, and 100 MB per conversation. Macro-enabled Office files are rejected. Deleting a conversation removes its stored documents. Generated spreadsheet rows are written as values, not formulas.

LibreOffice and the document generators run in a separate non-root container with a read-only filesystem, a bounded temporary filesystem, CPU/memory/process limits, and no outbound network access. The worker is reachable only from the backend on a private internal Docker network; it has no published host port. Document parsing still has inherent risk; keep the service on a trusted machine. For Compose deployments, set a unique `DOCUMENT_WORKER_TOKEN` in the shell or repository-root `.env` if you replace the local-development default.

To rebuild the document path after changing its Dockerfile or worker code:

```bash
docker compose up --build -d document-worker backend frontend
```

When running FastAPI directly in the same WSL distribution as Docker, start the worker with `docker compose up --build -d document-worker`, then set `DOCUMENT_WORKER_URL` in `backend/.env` to the worker's private container IP on port `8766`. Find that IP with `docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(docker compose ps -q document-worker)"`. The IP can change when the worker is recreated, so Docker Compose for both backend and worker is recommended.

## Headless QGIS maps

Attach GeoJSON, GeoPackage, zipped Shapefile (`.shp`, `.shx`, and `.dbf` together), coordinate CSV, or GeoTIFF files from the paperclip menu. Ask Vesper to inspect the fields and render a map; the LLM calls the isolated QGIS tools to inspect the dataset, choose a field and style, then return a downloadable PNG map preview in chat. Numeric fields can be mapped as quantile choropleths, categorical fields as categorized maps, and CSV point maps use the longitude/latitude columns you specify.

The QGIS worker uses Debian's headless `python3-qgis` and GDAL provider packages (QGIS 3.40 LTR), with NumPy and Pandas for analysis. It does not install the QGIS desktop application or an X server. It runs non-root, read-only, with bounded temporary storage, CPU/memory/process limits, and no outbound network access. The worker is reachable only from the backend on a private internal Docker network. It does not fetch basemaps or geocode locations; maps use the uploaded dataset only.

GIS uploads share the document limits: 20 MB per file, four files and 40 MB per message, and 100 MB per conversation. Shapefile components must be in one ZIP archive. To use QGIS with a host-run backend, start `gis-worker` through Compose and configure `GIS_WORKER_URL` to the worker container's private IP on port `8767` and `GIS_WORKER_TOKEN` to the same token provided to the worker. As with other workers, using Compose for both backend and GIS worker is recommended.

## Run locally (Windows PowerShell)

Open a PowerShell terminal at the repository root.

### 1. Configure and start the backend

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker build --file Dockerfile.kernel --tag vesper-python-kernel:latest .
Copy-Item .env.example .env
notepad .env
```

In `backend/.env`, set `NVIDIA_API_KEY` and replace `JWT_SECRET` with a long, random value. To use Nemotron 3.5 Super VL, set `NEMOTRON_API_KEY` (or use the shared NVIDIA key). `PREMIUM_ACCESS_CODE` is optional and enables the premium-model unlock code. Keep these values private and do not commit `.env`.

After signing in with the address configured in `DEVELOPER_EMAIL`, open **Developer** in the sidebar to register models system-wide or manage shared skills. Add an OpenAI-compatible chat-completions URL, model ID, API key, access tier, and optional vision support. Registered keys are encrypted in the system database and never returned by its API; set a persistent `MODEL_KEY_ENCRYPTION_KEY` (generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). When unset, Vesper derives the encryption key from `JWT_SECRET`, so changing that secret will make saved provider keys unreadable. Registering the built-in Nemotron ID there lets you manage its key in the Developer page instead of `NEMOTRON_API_KEY`. In **Shared skills**, add reusable Markdown playbooks up to 40,000 characters and enable them for all models; models receive a concise skill catalog and load relevant instructions on demand. Chat activity labels report actions such as running Python or browsing, not private chain-of-thought; provider-supplied reasoning is shown separately when available.

The Python execution feature uses the locally built `vesper-python-kernel:latest` image, which includes IPython, nbformat, NumPy, pandas, SciPy, scikit-learn, seaborn, statsmodels, Matplotlib, and Plotly for rich notebook outputs. It runs one persistent Jupyter kernel container per conversation with internet access disabled by default, a read-only container filesystem, dropped Linux capabilities, and memory, CPU, process-count, scratch-space, output-size, and execution-time limits. The conversation owner can enable internet access with the switch in the Terminal tab; this attaches a separate Docker bridge network to that conversation's kernel and gives both Python code and terminal commands network access until disabled. The workspace panel also provides an owner-only Linux command console in the same container; commands run as the unprivileged kernel user, are limited to 30 seconds and 64 KB of output, and can write only to bounded scratch space. CSV/Excel uploads and explicitly requested browser downloads are mounted read-only at `/uploads`, where both Python and the terminal can read them. Persistent `cd` commands change directories only within `/workspace`, `/uploads`, and `/tmp`. The owner can download regular files under `/workspace`, `/uploads`, or `/tmp` through the terminal panel, up to 20 MB per file; paths resolving outside those locations are rejected, and final-component symlinks are not followed. Uploaded files and browser downloads live in a per-conversation Docker volume; scratch files are limited to a 128 MB temporary filesystem. Build the image whenever its Dockerfile or `terminal_runner.py` changes. If Docker is unavailable, Python execution returns an explicit error and never falls back to running code in the FastAPI process.

Browser automation uses the Compose `browser-worker` service. When running FastAPI directly on the host for development, start it with `docker compose up --build -d browser-worker` and set `BROWSER_WORKER_URL=http://127.0.0.1:8765` in `backend/.env`; the worker token must match the value shared with the container. Browser sessions are isolated by conversation, limited by `BROWSER_MAX_SESSIONS`, and expire after `BROWSER_SESSION_IDLE_MINUTES`. The browser does not reuse your desktop browser profile or its logins. Localhost access requires the worker to run in Docker with host-gateway support.

Document generation and conversion use the Compose `document-worker` service. In a host-run FastAPI setup, point `DOCUMENT_WORKER_URL` at the worker container IP as described above; uploaded and generated files are persisted under `DOCUMENT_STORAGE_DIR`.

QGIS map inspection and rendering use the Compose `gis-worker` service. Host-run FastAPI must point `GIS_WORKER_URL` at the worker container IP and use the matching `GIS_WORKER_TOKEN`; maps are stored alongside other conversation document assets.

Kernel containers and upload volumes persist across backend restarts without sharing host application files with Python. CSV and Excel uploads are limited to 20 MB per file and 100 MB per conversation. The default maximum is 8 concurrent kernels, configurable with `PYTHON_MAX_SESSIONS`. Sessions are removed when a conversation is deleted, when explicitly deleted in the Python panel, or after the configured idle timeout.

For a trusted, local Vesper instance, set `SHARE_CONVERSATIONS_ACROSS_USERS=true` in `backend/.env` to make every conversation, message, and Python output visible to all signed-in accounts and allow them to chat. Conversation owners retain control of renaming, deletion, model selection, message editing, uploads, and kernel lifecycle actions. Leave this disabled on public or untrusted deployments. CORS remains restricted; configured localhost origins also permit `127.0.0.1` and `[::1]` on the same port. Jupyter ports remain private.

Start the API in that terminal:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

The SQLite database is created automatically at the path configured by `DATABASE_URL` (the example uses `backend/data/vesper.db`).

### 2. Start the frontend

Open a second PowerShell terminal at the repository root:

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173` in your browser. Keep both terminals running while using Vesper; the frontend proxies API requests to `http://127.0.0.1:8001`.

### Local development with Docker Engine in WSL

Run the backend in the same WSL distribution as Docker Engine so the Docker SDK can use its Unix socket. Build the kernel image from the WSL-mounted `backend` directory, then start Uvicorn there on port `8001`; the Windows Vite frontend can use `http://localhost:5173` through WSL localhost forwarding. A Windows-hosted backend expects Docker Desktop's Docker endpoint and cannot use the WSL Unix socket directly.

### Run checks

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests

cd ..\frontend
npm run build
npm run lint
```

## Security

The NVIDIA API key belongs only in `backend/.env`. Never add it to Vite variables or frontend code. Do not commit `backend/.env` or share its contents.

Python code runs only in the isolated kernel containers; the API process never evaluates submitted code. The backend requires a trusted Docker Engine because it creates and manages those containers. Do not expose the Docker daemon to untrusted users.

Office and PDF parsing runs only in the isolated document worker; the FastAPI process never opens uploaded document contents. The document worker has no outbound network access and is not published beyond the local host.

Geospatial parsing and map rendering run in the isolated QGIS worker. Uploaded archives are checked for traversal paths, symlinks, expansion limits, and required Shapefile components before processing. The GIS worker has no outbound network access and accepts only bounded file uploads and declarative map parameters; it never runs LLM-provided Python code.

stee1011

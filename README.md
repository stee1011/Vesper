# Vesper

Vesper is a full-stack AI chat workstation built with React, TypeScript, FastAPI, SQLite, and NVIDIA hosted inference.

## Requirements

- Python 3.10 or newer
- Node.js 20.19 or newer (or 22.12 or newer) and npm
- An NVIDIA API key for model inference
- Docker Engine or Docker Desktop, running and accessible to the backend

## Run the full application with Docker Compose

Docker Compose is the recommended way to run Vesper. It builds the FastAPI backend, production React/Nginx frontend, and isolated Python kernel image.

### Install Docker for your platform

- **Linux:** Install Docker Engine and the Compose plugin for your distribution using the [Docker Engine guide](https://docs.docker.com/engine/install/) and [Compose plugin guide](https://docs.docker.com/compose/install/linux/). Confirm `docker compose version` works.
- **Windows:** Install and start [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/) with its WSL 2 engine enabled. Compose commands below work in PowerShell.
- **WSL 2:** Either use Docker Desktop's [WSL integration](https://docs.docker.com/desktop/features/wsl/) and enable your Ubuntu distribution in Docker Desktop settings, or install Docker Engine inside WSL. With a native WSL engine, run Docker commands in that same distribution and enable/start the service with `sudo systemctl enable --now docker`. Do not mix a Windows-hosted backend with a Docker socket that exists only inside WSL.

### Configure and start

Create `backend/.env` from the example without overwriting an existing file, then set `NVIDIA_API_KEY` or `NEMOTRON_API_KEY`, a strong `JWT_SECRET`, and `DEVELOPER_EMAIL`. Set a persistent `MODEL_KEY_ENCRYPTION_KEY` before registering provider keys; changing `JWT_SECRET` later otherwise makes keys encrypted with it unreadable. Keep `.env` private.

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

Useful commands (Linux, WSL, or PowerShell):

```text
docker compose ps
docker compose logs -f backend
docker compose down
```

`docker compose down` stops the services but preserves the database and kernel upload volumes. To use a different frontend port, set `VESPER_PORT` in the root Compose `.env` file and include that origin in `CORS_ORIGINS`.

Vesper's model settings default to **16,384 maximum tokens** and **medium reasoning effort**. The earlier 4,096-token settings limit rejected attempts to save a 16,384-token budget with HTTP 422, leaving the old smaller budget in place. Since reasoning consumes part of the output budget, short budgets could end with `finish_reason=length`. Live tests of the configured NVIDIA endpoint succeeded with 16,384 tokens and medium effort; the specific historical generic provider failure could not be reproduced. Provider HTTP statuses and request IDs are now logged to help diagnose future failures.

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

After signing in with the address configured in `DEVELOPER_EMAIL`, open **Developer** in the sidebar to register models system-wide. Add an OpenAI-compatible chat-completions URL, model ID, API key, access tier, and optional vision support. Registered keys are encrypted in the system database and never returned by its API; set a persistent `MODEL_KEY_ENCRYPTION_KEY` (generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). When unset, Vesper derives the encryption key from `JWT_SECRET`, so changing that secret will make saved provider keys unreadable. Registering the built-in Nemotron ID there lets you manage its key in the Developer page instead of `NEMOTRON_API_KEY`.

The Python execution feature uses the locally built `vesper-python-kernel:latest` image, which includes NumPy, pandas, SciPy, scikit-learn, seaborn, statsmodels, Matplotlib, and Plotly. It runs one persistent Jupyter kernel container per conversation with no network access, a read-only container filesystem, dropped Linux capabilities, and memory, CPU, process-count, scratch-space, output-size, and execution-time limits. Uploaded files live in a per-conversation Docker volume mounted read-only in the kernel; scratch files are limited to a 128 MB temporary filesystem. Build the image whenever its Dockerfile changes. If Docker is unavailable, Python execution returns an explicit error and never falls back to running code in the FastAPI process.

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

stee1011

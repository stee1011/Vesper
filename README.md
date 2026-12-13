# Vesper

Vesper is a full-stack AI chat workstation built with React, TypeScript, FastAPI, SQLite, and NVIDIA hosted inference.

## Requirements

- Python 3.10 or newer
- Node.js 20.19 or newer (or 22.12 or newer) and npm
- An NVIDIA API key for model inference

## Run locally (Windows PowerShell)

Open a PowerShell terminal at the repository root.

### 1. Configure and start the backend

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

In `backend/.env`, set `NVIDIA_API_KEY` and replace `JWT_SECRET` with a long, random value. `PREMIUM_ACCESS_CODE` is optional and enables the premium-model unlock code. Keep these values private and do not commit `.env`.

Start the API in that terminal:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

The SQLite database (`backend/vesper.db`) is created automatically.

### 2. Start the frontend

Open a second PowerShell terminal at the repository root:

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173` in your browser. Keep both terminals running while using Vesper; the frontend proxies API requests to `http://127.0.0.1:8001`.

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

stee1011

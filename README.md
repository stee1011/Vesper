# Vesper

Vesper is a full-stack AI chat workstation built with React, TypeScript, FastAPI, SQLite, and NVIDIA hosted inference.

## Start

Backend:

```powershell
cd backend
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Set NVIDIA_API_KEY and JWT_SECRET in .env
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

Frontend:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

## Security

The NVIDIA API key belongs only in `backend/.env`. Never add it to Vite variables or frontend code.

stee1011

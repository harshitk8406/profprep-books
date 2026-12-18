# ProfPrep Textbook RAG (100% Free-Tier Stack)

A web application that answers professional university exam ("prof exam") questions strictly from textbook PDFs, formatted by mark weight (`2–3`, `5`, or `10–15` marks) with **exact book & page citations**.

## Architecture (Zero Credit Card, 100% Free Tier)

- **Frontend (`frontend/`)**: Next.js (App Router, TypeScript, Tailwind CSS) deployed on **Vercel Hobby** (free, 100 GB/month bandwidth).
- **Backend (`backend/`)**: FastAPI deployed on **Render Free Web Service** (512 MB RAM, 0.1 CPU). Uses lightweight HTTP calls to Turso and Groq APIs so memory stays well under 512 MB.
- **Database**: **Turso Starter** (**5 GB free storage**, no credit card) storing book metadata, FTS5 keyword index, and native `F32_BLOB(384)` DiskANN vector embeddings in one SQL database.
- **Embeddings & LLM**: Local **FastEmbed** (`BAAI/bge-small-en-v1.5`, 384 dimensions, zero API rate limits!) + **Groq API** free tier (`openai/gpt-oss-120b`) for ultra-fast exam-formatted answer generation.
- **Local Ingestion (`ingest/`)**: Runs **on your PC** (never on Render) to parse ~670 MB+ of PDFs page-by-page with PyMuPDF and upload chunks + vectors to Turso.

---

## Step 1: Create Free Cloud Accounts (No Credit Card)

1. **Turso** (Database):
   - Sign up at [turso.tech](https://turso.tech) (GitHub login, no card).
   - Install the Turso CLI or create a database from the dashboard:
     ```bash
     turso db create profprep-books
     turso db show profprep-books --url
     turso db tokens create profprep-books
     ```
2. **GroqCloud** (Free LLM API):
   - Sign up at [console.groq.com](https://console.groq.com) (no credit card) and create an API key at [console.groq.com/keys](https://console.groq.com/keys).

---

## Step 2: Ingest Your Textbook PDFs Locally (`ingest/`)

> **Important:** Run this on your own PC—not on Render's 512 MB free instance.

```bash
cd ingest
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env
```

Fill in `ingest/.env` with your `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN`, put all PDFs into `ingest/books/`, and run:

```bash
python ingest.py --pdf-dir ./books
```

*(If upgrading from an older 768-dim schema, pass `--reset` once to recreate the Turso tables for 384-dim vectors.)*

- **Printed vs. PDF page numbers:** `ingest.py` reads PDF page labels automatically. If a book has preface pages causing an offset (e.g., PDF page 15 = printed page 1), create `ingest/books/books_config.json`:
  ```json
  {
    "robbins.pdf": {
      "title": "Robbins Basic Pathology",
      "subject": "Pathology",
      "page_offset": 14
    }
  }
  ```
- **Resumable:** If interrupted, re-run the same command and it skips already uploaded chunks.

---

## Step 3: Deploy Backend on Render (Free Tier)

1. Push this repository to GitHub (`.gitignore` excludes `.env`, `node_modules`, and `*.pdf`).
2. In [Render](https://render.com), click **New → Blueprint** (uses `render.yaml`) or **New → Web Service**:
   - **Root Directory:** `backend`
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - **Plan:** `Free`
3. Set Environment Variables in Render:
   - `TURSO_DATABASE_URL`
   - `TURSO_AUTH_TOKEN`
   - `GROQ_API_KEY`
   - `ALLOWED_ORIGINS` (set to your Vercel URL once deployed, e.g. `https://profprep.vercel.app`)

---

## Step 4: Deploy Frontend on Vercel (Hobby Free Tier)

1. In [Vercel](https://vercel.com), import your GitHub repository:
   - **Root Directory:** `frontend`
   - **Framework Preset:** `Next.js`
2. Add Environment Variable:
   - `NEXT_PUBLIC_API_URL` = your Render service URL (e.g. `https://profprep-backend.onrender.com`)
3. Deploy and copy your Vercel URL back into Render's `ALLOWED_ORIGINS`.

---

## Local Development & Testing

### Backend tests (uses local in-memory SQLite + mocked AI, no keys needed)
```bash
cd backend
pip install -r requirements.txt pytest
pytest
```

### Frontend local build
```bash
cd frontend
npm install
npm run build
```

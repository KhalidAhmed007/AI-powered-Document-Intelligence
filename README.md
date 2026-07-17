# Medical Device Document Backend

A FastAPI backend for parsing, versioning, and AI-assisted QA generation of medical device technical documents.

---

## Tech Stack

| Layer | Technology | Rationale |
|---|---|---|
| API Framework | FastAPI | Async-native, automatic OpenAPI docs, Pydantic integration |
| ORM | SQLAlchemy 2.0 | Type-safe mapped_column API, async-ready |
| Database | SQLite (dev) / PostgreSQL (prod) | Zero-config locally; swap URL for production |
| Validation | Pydantic v2 | 10× faster than v1, strict mode, from_attributes |
| PDF Parsing | pdfplumber | Font metadata + native table extraction |
| AI / LLM | google-generativeai (Gemini) | Direct SDK, explicit prompts, no LangChain overhead |
| Testing | pytest + httpx | ASGI test client for full integration tests |

---

## Project Structure

```
tri9t-ai-assignment/
├── app/
│   ├── api/
│   │   ├── deps.py              # Shared FastAPI dependencies
│   │   └── v1/
│   │       ├── __init__.py      # v1 router assembly
│   │       └── endpoints/       # One module per resource group
│   ├── core/
│   │   ├── config.py            # Pydantic Settings (reads .env)
│   │   └── logging.py           # Structured logging
│   ├── db/
│   │   ├── base.py              # SQLAlchemy DeclarativeBase + mixins
│   │   ├── session.py           # Engine, SessionLocal, get_db
│   │   └── init_db.py           # Schema creation utility
│   ├── models/                  # SQLAlchemy ORM models
│   ├── schemas/                 # Pydantic request/response models
│   │   └── common.py            # Shared base model + envelopes
│   ├── services/                # Pure business logic (no FastAPI)
│   └── utils/
│       ├── hashing.py           # SHA-256 helpers
│       └── path_utils.py        # Materialized path helpers
├── data/
│   ├── uploads/                 # Uploaded PDFs (git-ignored)
│   └── outputs/                 # Generated QA exports (git-ignored)
├── tests/
├── .env.example
├── requirements.txt
└── README.md
```

---

## Getting Started

### 1. Clone and enter the project

```bash
git clone <repo-url>
cd tri9t-ai-assignment
```

### 2. Create and activate a virtual environment

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

```bash
copy .env.example .env   # Windows
# cp .env.example .env   # macOS / Linux
```

Edit `.env` and set at minimum:
- `GEMINI_API_KEY` — your Google Gemini API key
- `SECRET_KEY` — a random 32-byte hex string (`openssl rand -hex 32`)

### 5. Run the development server

```bash
uvicorn app.main:app --reload
```

API documentation: http://localhost:8000/api/v1/docs

Health check: http://localhost:8000/health

---

## Running Tests

```bash
pytest tests/ -v
```

---

## Development Phases

| Phase | Scope |
|---|---|
| 1 | Foundation (current) — DB, config, utils |
| 2 | PDF parsing + document tree API |
| 3 | Versioning + diff computation |
| 4 | Named selections |
| 5 | Gemini QA generation + staleness detection |
| 6 | Polish, error handling, integration tests |

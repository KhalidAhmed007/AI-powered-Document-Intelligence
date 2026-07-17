# Medical Document Intelligence Backend

The Medical Document Intelligence Backend is an enterprise-ready FastAPI system designed for parsing dense hierarchical medical device technical manuals, tracking version drifts, managing custom document selections, and generating validated QA verification test cases with real-time staleness detection.

---

## Architecture

The backend divides data storage between SQLite and MongoDB based on access patterns, data lifetimes, and relational requirements:

```mermaid
graph TD
    Client[REST Client / UI] -->|HTTP Requests| FastAPI[FastAPI Application]
    FastAPI -->|Relational Data| SQLite[(SQLite Database)]
    FastAPI -->|Generation Run Logs| MongoDB[(MongoDB Database)]
    FastAPI -->|Structured AI Generation| Gemini[Google Gemini SDK]
    FastAPI -->|Processing PDFs| Parser[PDF Parser Pipeline]
```

- **SQLite**: Stores structured, highly-relational document metadata, version tracking, selections, and hierarchical node trees using SQLAlchemy 2.0.
- **MongoDB**: Stores generated test cases, execution prompts, model metadata, latency, and token counts, keeping SQLite isolated from transient run logs.
- **Gemini SDK**: Interfaces with Google's GenAI API using structured JSON mode schema enforcement.

---

## Tech Stack

| Layer | Technology | Rationale |
|---|---|---|
| **API Framework** | FastAPI | Asynchronous lifecycle, automatic Swagger UI, Pydantic integration |
| **ORM** | SQLAlchemy 2.0 | Type-safe mapped_column API, async-ready |
| **Relational Database** | SQLite | Zero-config locally; swap URL for PostgreSQL in production |
| **Document Store** | MongoDB | Highly flexible schema, optimal for run logs and LLM output storage |
| **Validation** | Pydantic v2 | Strict validation, fast parsing, and JSON mode schema matching |
| **PDF Parsing** | pdfplumber | Precise font metrics and layout-aware table extraction |
| **AI / LLM** | google-genai | Official Google SDK complying with modern standards |
| **Testing** | pytest + mongomock | Fast, isolated unit and integration testing without database side effects |

---

## Installation

### 1. Clone and enter the project
```bash
git clone <repo-url>
cd tri9t-ai-assignment
```

### 2. Set up Virtual Environment
```bash
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

---

## Environment Variables

Create a `.env` file in the root directory:
```ini
# Core Configuration
SECRET_KEY=generate_a_random_32_byte_hex_string
API_V1_STR=/api/v1
PROJECT_NAME="Medical Device Document Intelligence"
DEBUG=True

# Database Configuration
DATABASE_URL=sqlite:///./app.db
MONGO_URI=mongodb://localhost:27017
MONGO_DB_NAME=medical_device_qa

# LLM Integration
GEMINI_API_KEY=your_google_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash
```

---

## Running the Server

Start the development server using `uvicorn`:
```bash
uvicorn app.main:app --reload
```
- **API Documentation (Swagger UI)**: http://localhost:8000/api/v1/docs
- **Health Check**: http://localhost:8000/health

---

## Database Initialization

SQLite database schemas are initialized automatically during the FastAPI application startup lifecycle hook (`lifespan`), executing `init_db()` under `app/db/init_db.py`. 
No manual migrations are required for local development.

---

## API Endpoints

### 1. Document Ingestion
- `POST /api/v1/ingest` — Uploads and parses a technical manual PDF to create a new `Document` and `DocumentVersion`.

### 2. Document & Node Browsing
- `GET /api/v1/documents` — List all registered documents.
- `GET /api/v1/documents/{document_id}/versions` — List all parsed versions of a document.
- `GET /api/v1/documents/versions/{version_id}/tree` — Retrieve the complete hierarchical node tree.
- `GET /api/v1/documents/nodes/{node_id}` — Get details of a specific node.

### 3. Document Search
- `GET /api/v1/documents/versions/{version_id}/search?query=xxx` — Perform case-insensitive search over nodes in a document version.

### 4. Version Diffs
- `GET /api/v1/diff?old_version_id=x&new_version_id=y` — Compute changes between two versions of the same document, returning summary details and individual node changes.

### 5. Selections
- `POST /api/v1/selections` — Create a custom named selection of nodes pinned to a specific version.
- `GET /api/v1/selections/{id}` — Retrieve the selection meta and nodes.

### 6. QA Generation & Staleness
- `POST /api/v1/generate` — Generate 3-5 QA test cases from a selection.
- `GET /api/v1/generate/{selection_id}` — Retrieve the latest generated test cases and evaluate their staleness.

---

## Testing

Run the complete test suite using `pytest`:
```bash
pytest
```
Unit tests run using an in-memory SQLite instance and `mongomock` to simulate MongoDB collections.

---

## How Versioning Works

1. **Logical Identification**: Each node is assigned a path-based `logical_node_id` (e.g. `safety/warnings`).
2. **Version Isolation**: Every uploaded document revision creates a new `DocumentVersion`. Nodes in the new version are parsed and stored independently.
3. **Immutability of Selections**: Custom selections refer to specific node IDs that are physically linked to a specific version. This prevents structural edits to the document from corrupting historical selections.

---

## How to Re-Ingest v2

To update a document and test version comparison or staleness:
1. Hit `POST /api/v1/ingest`.
2. Use the **same `document_name`** as the original document.
3. Upload the revised PDF.
4. The system automatically detects the existing document, increments the version number, parses the new node tree, and marks the status as `DONE`.
5. Call `GET /api/v1/diff` or `GET /api/v1/generate/{selection_id}` to compute diffs and detect staleness.

---

## Limitations

1. **Renames Treated as Deleted/Added**: Renaming a heading alters its `logical_node_id`, making the system treat it as a deletion of the old node and addition of a new one.
2. **Binary Hash Comparison**: Hash comparison is binary. A minor typo fix triggers a `MODIFIED` state just like a complete section rewrite.
3. **No Added Adjacent Nodes Detection**: Staleness is only evaluated on the nodes belonging to the selection. If new paragraphs/headings are added adjacent to or within the selection scope in the new version, they are not caught since they weren't in the original selection.

---

## Future Improvements

1. **Semantic Heading Rename Detection**: Using sentence embedding models (cosine similarity) to identify section renames.
2. **Ancestor-Change Cascade Tracking**: Verifying hashes up the ancestry path of selected nodes to flag staleness if parent sections undergo structural movements.
3. **Incremental LLM Regeneration**: Mapping test cases to individual logical node IDs and only calling the LLM for nodes marked as `MODIFIED` or `ADDED` to optimize API cost.

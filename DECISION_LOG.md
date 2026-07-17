# Architectural Decision Log (ADR)

This log records the architectural decisions made during the development of the Medical Document Intelligence Backend, along with their context, alternatives considered, and consequences.

---

## ADR 1: Database Partitioning (SQLite + MongoDB)

### Status
Accepted

### Context
Technical manual nodes form structured, deep hierarchies that require strong relational integrity (foreign keys, cascade deletes, unique path constraints).
Conversely, AI generation results, token usage records, and QA test cases have highly dynamic schemas that benefit from document-oriented storage. Storing generation runs in relational databases requires complex, wide schemas or JSON-in-TEXT hacks.

### Alternatives Considered
1. **SQLite Only**: Store generated test cases as JSON strings in a SQLite TEXT column. Rejected because it makes partial queries (e.g. searching for a test case ID or objective) difficult.
2. **MongoDB Only**: Store everything in MongoDB. Rejected because representing trees and managing deep cascade updates in a document store is highly complex.

### Consequences
- Nodes, selections, and document versions are strictly managed in SQLite.
- Generation logs, prompts, and outputs are saved in MongoDB.
- FastAPI controllers coordinate across both databases using clean abstractions (FastAPI dependencies).

---

## ADR 2: Materialized Paths for Hierarchy

### Status
Accepted

### Context
We need to represent the document tree structure. We need to know which section is nested under which, and in what sequence. Common SQL patterns include Adjacency List (parent_id references), Nested Sets, or Materialized Paths.

### Alternatives Considered
1. **Adjacency List only**: Simple to model, but requires complex recursive CTE queries to retrieve subtrees or calculate path depths.
2. **Nested Sets**: Fast reads, but updates/inserts require rewriting left/right bounds across the entire table.

### Decision
We use a **hybrid Adjacency List + Materialized Path** approach:
- Each node stores `parent_id` (Adjacency List) for direct lookups.
- Each node stores `path` (e.g., `1.2.1`) representing its location in the tree.

### Consequences
- Subtree retrieval is very fast: `SELECT * FROM node WHERE path LIKE '1.2.%'`.
- Depth calculation is trivial (count the dots in the path).

---

## ADR 3: Modern `google-genai` SDK vs Legacy `google-generativeai`

### Status
Accepted

### Context
Google has deprecated the legacy `google-generativeai` SDK in favor of the unified `google-genai` package. Legacy models and SDK packages face future breaking changes and performance deprecations.

### Decision
Utilize the modern `google-genai` SDK with explicit `Client(api_key=...)` instance initialization.

### Consequences
- Strict compliance with current Google standards.
- Supported JSON Schema configuration ensures structural responses.

---

## ADR 4: No-Auto-Regeneration on Staleness

### Status
Accepted

### Context
When a user retrieves generated test cases and the document version has changed, the test cases may be stale.

### Alternatives Considered
1. **Automatic Regeneration**: Automatically call Gemini when a change is detected. Rejected because it results in unpredictable API billing costs and high latency during simple GET requests.

### Decision
Identify staleness on read, report `status = STALE` with the diff details, but do not automatically trigger a new generation run. Let the user decide when to re-run the generation.

### Consequences
- Zero unexpected API cost overhead.
- GET requests remain highly performant.
- Client applications can display a warning banner ("These test cases are stale") and offer a "Regenerate" button.

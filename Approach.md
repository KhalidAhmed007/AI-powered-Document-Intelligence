# Technical Approach Document

This document describes the design decisions, engineering choices, database configurations, and algorithmic strategies implemented in the Medical Document Intelligence Backend.

---

## 1. Problem Understanding

Medical device documentation (such as technical manuals, safety instructions, and installation guides) is structurally dense and changes frequently. Keeping QA verification test cases in sync with these updates poses several key challenges:
- **Hierarchical Context**: Test cases must be generated with knowledge of the parent section and structural layout, rather than isolated text fragments.
- **Traceability**: Changes in the source documents must be detected immediately to warn QA engineers when their customized node selections have drifted.
- **Integrity**: Historical test cases generated on older versions must remain accessible and unchanged, requiring version-pinned selection mappings.
- **Reliability & LLM Cost Control**: LLMs can return malformed responses or drift in output schemas. The backend must enforce schema validation, self-heal minor errors, and avoid auto-regenerating output to control API billing.

---

## 2. Architecture

The system uses a clean separation of concerns:

```mermaid
graph TD
    UI[Client / UI] -->|1. Request| Route[FastAPI Endpoints]
    Route -->|2. Invoke Logic| Service[Services Layer]
    Service -->|3. Query metadata| SQLite[(SQLite Relational DB)]
    Service -->|4. Store generation runs| MongoDB[(MongoDB Doc Store)]
    Service -->|5. Call Gemini| LLM[Google Gemini API]
```

- **API Layer**: FastAPI handles routing, request/response validation using Pydantic, and dependency injection.
- **Service Layer**: Pure Python modules containing core business logic (hashing, diffing, staleness detection, and LLM orchestration).
- **Data Layers**: Separate databases handle relational structure and transient execution telemetry independently.

---

## 3. Database Design

### SQLite Schema (Relational Integrity)
Designed to store document structure, nodes, and version mappings:
- **Document**: Represents the root document entity.
- **DocumentVersion**: Tracks versions (`version_number`) and parse status (`ParseStatus.DONE`/`PENDING`/`FAILED`).
- **Node**: Stores heading hierarchy, logical path strings (`1.2.1`), type classification (`HEADING`, `PARAGRAPH`, `TABLE`), content hashes, parent-child references, and page numbers.
- **Selection & SelectionNode**: An M:N join table associating selections to explicit nodes. Pinned to a specific version to guarantee version-invariance.

### MongoDB Schema (Document Flexibility)
Designed to store QA generation run metadata in the `generated_testcases` collection using the Repository Pattern:
```json
{
  "_id": "ObjectId",
  "selection_id": 123,
  "node_hashes": ["hash1", "hash2"],
  "prompt": "Full reconstructed prompt...",
  "response": {
    "test_cases": [
      {
        "test_id": "TC-001",
        "title": "Voltage warning test",
        "objective": "Verify screen warning",
        "steps": ["Step 1...", "Step 2..."],
        "expected_result": "Result...",
        "severity": "critical"
      }
    ]
  },
  "generated_at": "ISODate",
  "model": "gemini-2.5-flash"
}
```

---

## 4. Tree Parsing Strategy

We parse the linear stream of text blocks extracted from PDFs into a tree structure:
- **Font Thresholding**: Detects headings based on font size and boldness.
- **Materialized Paths**: The `HierarchyBuilder` assigns a hierarchical path (e.g. `1.1.2`) during parsing. This allows the system to query parent-child branches efficiently using SQL `LIKE '1.1.%'` operations rather than expensive recursive joins.
- **Unique Logical Identifiers**: Nodes are assigned a `logical_node_id` slug (e.g. `safety/voltage-limits`) based on heading names. If duplicate headings exist within the same sibling hierarchy, a sequence suffix is added (e.g. `voltage-limits-2`).

---

## 5. Handling PDF Irregularities & Edge Cases

PDFs are irregular documents. The parser pipeline employs specific strategies to handle structural and formatting challenges:
- **Duplicate Headings**: Heading IDs are scoped under their parent heading paths (e.g. `safety/introduction` vs `operations/introduction`). When duplicate sibling headings occur at the same nesting level under the same parent, they are disambiguated by appending an incremental counter (e.g. `introduction-2`, `introduction-3`).
- **Skipped Heading Levels**: If a document structure skips levels (e.g. an H1 followed directly by an H3), the hierarchy stack pops any headings with level `>= 3` and attaches the H3 as a child of the H1, preventing dangling or broken trees.
- **Tables**: Extracted using layout-aware coordinate grids, and formatted into clean pipe-delimited Markdown text (`| Col 1 | Col 2 |`) to retain layout relationships for LLM prompt context.
- **Bullet Lists**: List items are identified, parsed, and joined using newlines while preserving their leading bullets (`•`, `-`), merging them into the section body.
- **Multi-Page Sections**: When a section spans multiple pages, paragraph blocks on subsequent pages are sequentially appended to the active heading section's body.
- **Wrapped Headings**: Lines of a single heading wrapped across page margins or columns are reconstructed by looking up consecutive blocks sharing identical font size, weight, and layout boundaries.
- **Orphan Paragraphs**: Content occurring before the first heading in a document (e.g. title pages, disclaimers) is grouped under a level 0 synthetic root section (`node_id="__root__"`) so it is never discarded.
- **Broken Formatting**: Character ligatures, excess carriage returns, backslashes, and trailing white spaces are stripped during block normalization to prevent noise in content hashes.

---

## 6. Version Matching Strategy

When comparing two versions of a document, the **Diff Engine** utilizes a multi-level matching priority system to align nodes and detect transitions:

1. **Exact Logical Node ID**: First, match nodes that share the identical path-scoped `logical_node_id` in both versions.
2. **Same Parent Path**: Align nodes located under the identical parent prefix path to maintain sub-section grouping structure even if leaf text shifts.
3. **Heading Similarity**: Compare heading labels for structural equivalence using semantic text overlap.
4. **Content Hash**: Check SHA-256 text hashes. If a node is relocated in the tree but maintains the exact hash, map it as the same section.
5. **Fuzzy Heading Match**: Apply character-level distance metrics (Levenshtein distance) to bind modified heading titles.
6. **Manual Fallback (Future Work)**: When heuristic thresholds fail, flag the node discrepancy for manual mapping by a user.

### Classification Rules
- **MOVED**: Same logical node mapping but immediate parent logical ID shifts.
- **MODIFIED**: Content hash differs while logical mapping remains constant.
- **ADDED / REMOVED**: Unmatched nodes in target or baseline versions.

---

## 7. LLM Prompt Design

Prompts are constructed programmatically:
- **Reconstructed Context**: Concatenates selected nodes in order of their sequence index. Headings are prefixed with their structural type (`[HEADING] Safety`).
- **System Instructions**: Configures a strict role definition ("You are a QA engineer specializing in medical device documentation") and specifies output structure.
- **Direct Directive**: Instructs the model to output *only* JSON matching the target schema, prohibiting markdown wrapping or preamble text.

---

## 8. Structured Output Validation

To ensure structural safety, the system enforces:
- **JSON Schema Mode**: The Gemini API configures `response_mime_type="application/json"` to force compliance.
- **Pydantic Validation**: Generates a runtime Pydantic schema model (`_LLMResponse`) checking for mandatory fields (`test_id`, `title`, `steps`, `expected_result`) and array lengths (3 to 5 test cases).

---

## 9. Retry Strategy

LLM responses are wrapped in a try-except block:
- **Self-Healing Fallback**: If Pydantic validation fails or the output JSON is malformed, the system triggers exactly one retry attempt.
- **Graceful Failure Logging**: If both attempts fail, the endpoint does not crash. It records the final error payload, sets the database run status to `failed`, and logs the error details in MongoDB.

---

## 10. Staleness Detection

Staleness detection is computed on the fly on retrieval (`GET /api/v1/generate/{selection_id}`):
- Compares the `node_hashes` list stored in MongoDB with the hashes of the selection's nodes in the latest parsed document version.
- Compiles a `diff_summary` recording the count of `modified`, `removed`, or `moved` selected nodes.
- If changes are detected, returns `status = STALE` along with the diff counts and reasons, leaving the decision to regenerate to the user to avoid unnecessary API billing.

---

## 11. Trade-offs

- **SQLite vs PostgreSQL**: SQLite was selected for local development for ease of setup. A production environment can easily transition to PostgreSQL by replacing `DATABASE_URL` in `.env`.
- **Heading-Only Diffs by Default**: Paragraph-level structural diffs are noisy due to positional shifts. We choose to diff headings by default to provide stable structural drift reports.

---

## 12. Known Failure Modes

- **Font Size Noise**: Scanned or poorly OCR'd PDFs can have irregular font sizing, occasionally resulting in paragraph blocks being parsed as headings.
- **Logical ID Suffix Collisions**: If nodes are moved extensively between sections and then returned to their original position, logical ID suffixes could increment differently, creating temporary false-positive diff alerts.

---

## 13. Future Improvements

1. **Semantic Heading Rename Detection**: Implement cosine similarity on sentence embeddings to identify if a heading was renamed (rather than deleted and added).
2. **Ancestor-Change Cascade Tracking**: Verify ancestry tree hashes up to the root to detect if grandparent changes impact leaf node meaning.
3. **Incremental LLM Regeneration**: Support regenerating test cases only for nodes classified as modified, keeping valid unchanged test cases intact.

# LeetBot

[**Try LeetBot live**](https://leetbot-lime.vercel.app/) · [Sign in](https://leetbot-lime.vercel.app/login) · [Create an account](https://leetbot-lime.vercel.app/register)

A full-stack RAG-powered LeetCode assistant. It gives context-aware hints, complexity analysis, and personalised problem recommendations without handing you the answer.

The live app searches over 3,000 problems using BM25 keyword search and dense LSA vectors. It combines the results with reciprocal rank fusion and reranks them using title, tag and statement matches. Gemini expands natural-language searches with HyDE or multiple query variants.

The first request after inactivity may take a minute while the free Render service wakes up.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         React Frontend (Vite)                        │
│                  localhost:5173  ──  VITE_API_URL                    │
└───────────────────────────────┬─────────────────────────────────────┘
                                │ HTTPS / REST + SSE
┌───────────────────────────────▼─────────────────────────────────────┐
│                        FastAPI Backend                               │
│                                                                      │
│  /auth   /users   /problems   /sessions                              │
│  /hints (POST + GET SSE)   /chat   /complexity   /recommend          │
│                                                                      │
│  ┌──────────────────── RAG Pipeline ────────────────────────────┐   │
│  │                                                               │   │
│  │  Query Transform (QUERY_TRANSFORM=true)                       │   │
│  │    Vague query ──► HyDE  (Gemini generates hypothetical doc)  │   │
│  │    Specific    ──► Multi-query (2–3 reformulations)           │   │
│  │                          │                                    │   │
│  │  Hybrid Retrieval (HYBRID_RETRIEVAL=true)                     │   │
│  │    Dense leg  ──► Chroma cosine similarity (Gemini embeds)    │   │
│  │    Sparse leg ──► BM25 in-process (rank-bm25)                 │   │
│  │    Fusion     ──► Reciprocal Rank Fusion (RRF)                │   │
│  │                          │                                    │   │
│  │  MongoDB Hydration                                            │   │
│  │    Child chunks ──► Full parent problem docs from MongoDB     │   │
│  │                          │                                    │   │
│  │  Cross-Encoder Rerank                                         │   │
│  │    local  ──► BAAI/bge-reranker-large (sentence-transformers) │   │
│  │    cohere ──► Cohere Rerank API                               │   │
│  │    Lost-in-the-middle reorder applied after rerank            │   │
│  │                          │                                    │   │
│  │  Semantic Cache (Redis + RedisVL HNSW)                        │   │
│  │    Hit  ──► return cached response                            │   │
│  │    Miss ──► Gemini LLM → write to cache (TTL 7 days)         │   │
│  └───────────────────────────────────────────────────────────────┘   │
└──────────────────────────────┬──────────────────────────────────────┘
                               │
          ┌────────────────────┼────────────────────┐
          ▼                    ▼                    ▼
   MongoDB Atlas           Chroma DB            Redis
   (problems, users,    (vector chunks,      (semantic hint
    hint_sessions)       Gemini embeds)        cache)

─────────────────── Offline Pipelines ───────────────────

  scraper/               ingestion/
  fetch.py  ──►          chunker.py  ──►  Typed chunks
  clean.py  ──►          embedder.py ──►  Gemini embeds
  upload.py ──► MongoDB  indexer.py  ──►  Chroma upsert
```

---

## Features

- **Staged Hints** — 6-stage Socratic hint progression (nudge → approach → walkthrough → solution), grounded in retrieved problem context
- **SSE Streaming** — hints stream token-by-token via Server-Sent Events
- **Semantic Cache** — per `(problem_id, stage)` Redis HNSW index; no cross-problem contamination
- **Complexity Analysis** — time and space complexity breakdown for submitted code via Gemini
- **Smart Recommendations** — problems matched to your skill level, history, and tags
- **Free-form Chat** — context-aware conversation about any LeetCode problem
- **JWT Auth** — register/login, persistent sessions and solved/attempted tracking
- **RAG Eval Harness** — offline faithfulness scoring with a golden dataset (`backend/rag/eval/`)

---

## Tech Stack

**Frontend**
- React 19 + Vite, Tailwind CSS v4, React Router, Axios

**Backend**
- FastAPI (Python 3.11+), fully async
- MongoDB Atlas — problems, users, hint sessions
- Chroma (local) — vector store, with BM25 keyword search for legacy snapshots
- Google Gemini — LLM inference and `gemini-embedding-001` text embeddings (768 dimensions)
- Redis + RedisVL — semantic response cache (HNSW per scope)
- `rank-bm25` — BM25 sparse retrieval
- `sentence-transformers` — local CrossEncoder reranker (`BAAI/bge-reranker-large`)
- LangChain (`langchain-google-genai`, `langchain-chroma`)
- JWT (`python-jose`) + `passlib[bcrypt]`

**Data Pipelines**
- `scraper/` — fetch → clean → upload to MongoDB (LeetCode GraphQL, respects rate limits)
- `ingestion/` — chunk → embed → upsert into Chroma (batched, idempotent via `doc_id`)

---

## Project Structure

```
LEETBOT/
├── backend/
│   ├── main.py               # App entry point, CORS, router registration
│   ├── config.py             # All settings via env vars (_Settings class)
│   ├── db.py                 # MongoDB + Chroma init, BM25 warm-up on startup
│   ├── retriever.py          # Public facade re-exporting retrieve_and_rerank
│   ├── auth/                 # JWT, bcrypt, OAuth2 dependency
│   ├── models/               # Pydantic schemas (domain + user)
│   ├── routers/
│   │   ├── auth.py           # POST /auth/register, /auth/login
│   │   ├── users.py          # GET/PATCH /users/me, mark solved/attempted
│   │   ├── problems.py       # GET /problems, /problems/search, /problems/{slug}
│   │   ├── sessions.py       # CRUD /sessions
│   │   ├── hints.py          # POST /hints/{slug}, GET /hints/{slug}/stream
│   │   ├── chat.py           # POST /chat
│   │   ├── complexity.py     # POST /complexity
│   │   └── recommend.py      # POST /recommend
│   └── rag/
│       ├── retriever.py      # Main pipeline: retrieval → hydration → rerank
│       ├── hybrid_retriever.py  # Dense + BM25 + RRF fusion
│       ├── bm25_index.py     # In-process BM25 singleton (warm on startup)
│       ├── query_transform.py   # HyDE (vague) + multi-query (specific)
│       ├── cache.py          # Redis semantic cache (RedisVL, per scope)
│       └── eval/             # Offline RAG evaluation harness
│           ├── pipeline.py   # End-to-end eval runner
│           ├── scorer.py     # Ragas metrics (faithfulness, precision, recall)
│           ├── schema.py     # Eval data models
│           ├── golden_dataset.json
│           └── run.py        # CLI: python -m backend.rag.eval.run
│
├── scraper/
│   ├── fetch.py              # Scrapes LeetCode GraphQL API
│   ├── clean.py              # HTML → plain text, parses examples/constraints
│   ├── upload.py             # Bulk upserts cleaned docs to MongoDB
│   └── run.py                # Orchestrates fetch → clean → upload
│
├── ingestion/
│   ├── chunker.py            # Splits problem docs into typed semantic chunks
│   ├── embedder.py           # Shared Gemini embeddings
│   ├── indexer.py            # Idempotent upsert into Chroma by doc_id
│   └── run.py                # Batched pipeline with retry on 429
│
├── scripts/
│   ├── create_indexes.py     # One-time MongoDB index creation
│   └── rebuild_chroma.py     # Safe Chroma rebuild with backup + validation
│
├── frontend/                 # React SPA
├── render.yaml               # Render.com deployment config
├── requirements.txt
└── .env.example
```

---

## Getting Started

### Prerequisites

- Python 3.13
- Node.js 24
- Git LFS for the bundled Chroma snapshot
- MongoDB Atlas cluster
- Google Gemini API key (generation and embeddings)
- Redis with vector search, if using the optional semantic cache

### 1. Clone and install

```bash
git clone <repo-url>
cd LEETBOT
git lfs pull
pip install -r requirements.txt
cd frontend && npm ci && cd ..
```

### 2. Configure environment

```bash
cp .env.example .env
# Fill in the required variables (see table below)
```

Generate a JWT secret:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

### 3. Prepare the problem corpus

```bash
python scripts/create_indexes.py
python -m scripts.check_chroma
```

Use a MongoDB database populated with the problems that match the bundled Chroma snapshot. For a fresh database, see the data pipeline below. Run ingestion when you need to build a new snapshot for a different corpus.

### 4. Start the backend

```bash
uvicorn backend.main:app --reload
# API:  http://localhost:8000
# Docs: http://localhost:8000/docs
```

### 5. Start the frontend

```bash
cd frontend && npm run dev
# UI: http://localhost:5173
```

---

## Environment Variables

| Variable | Default | Required | Description |
|---|---|---|---|
| `MONGO_URI` | — | ✓ | MongoDB Atlas connection string |
| `MONGO_DB_NAME` | `leetbot_db` | | Database name |
| `GEMINI_API_KEY` | — | ✓ | Gemini key for generation, Chroma embeddings, and the optional semantic cache |
| `GEMINI_MODEL_NAME` | `gemini-3.6-flash` | | LLM model for hints, chat, complexity, recommendations |
| `GEMINI_EMBEDDING_MODEL` | `models/gemini-embedding-001` | | Text embedding model used by the Gemini index |
| `GEMINI_EMBEDDING_DIMENSIONS` | `768` | | Vector dimensions. Changing the model or dimensions requires rebuilding the index. |
| `JWT_SECRET` | — | ✓ | Random hex string |
| `JWT_EXPIRE_MINUTES` | `1440` | | Token TTL (24 hours) |
| `CORS_ORIGINS` | `http://localhost:5173` | | Comma-separated allowed origins |
| `CHROMA_PATH` | `./chroma_db` | | Local Chroma persistence directory |
| `CHROMA_COLLECTION` | `leetcode_chunks` | | Chroma collection name |
| `HYBRID_RETRIEVAL` | `true` | | Enable BM25 + dense fusion |
| `QUERY_TRANSFORM` | `true` | | Enable HyDE / multi-query expansion |
| `HYBRID_CANDIDATE_K` | `30` | | Total candidates after RRF fusion |
| `RERANKER_BACKEND` | `local` | | `local` (install `sentence-transformers`), `cohere` (install `cohere`), or `disabled` (use retrieval order) |
| `RERANKER_CANDIDATE_K` | `25` | | Candidates fetched from Chroma before reranking |
| `RERANKER_TOP_N` | `4` | | Documents kept after reranking |
| `RERANKER_THRESHOLD` | `-5.0` | | Min rerank score (local logits: use `-5.0`; Cohere: use `0.05`) |
| `RERANKER_LOCAL_MODEL` | `BAAI/bge-reranker-large` | | sentence-transformers CrossEncoder model |
| `COHERE_API_KEY` | — | | Required only when `RERANKER_BACKEND=cohere` |
| `REDIS_URL` | empty | | URL for a Redis instance with vector search. An empty value disables the semantic cache. |
| `SEMANTIC_CACHE_THRESHOLD` | `0.92` | | Min cosine similarity for a cache hit |
| `SEMANTIC_CACHE_TTL_S` | `604800` | | Cache TTL in seconds (7 days) |
| `INGESTION_BATCH_SIZE` | `10` | | Problems per ingestion batch |
| `LEETCODE_SESSION` | — | | Cookie for the LeetCode scraper |
| `SCRAPE_DELAY` | `1.5` | | Seconds between scrape requests |

---

## API Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | — | MongoDB + Chroma status |
| `POST` | `/auth/register` | — | Register, returns JWT |
| `POST` | `/auth/login` | — | Login, returns JWT |
| `GET` | `/problems` | — | Paginated problem list |
| `GET` | `/problems/search` | JWT | Problem search with a 3–256 character query, up to 10 requests per rolling minute and 100 per rolling 24 hours per account. Limit responses are `429` with `Retry-After`. |
| `GET` | `/problems/{slug}` | — | Problem detail |
| `POST` | `/sessions` | ✓ | Create or resume a hint session |
| `GET` | `/sessions/me` | ✓ | All sessions for current user |
| `GET` | `/sessions/{id}` | ✓ | Single session |
| `DELETE` | `/sessions/{id}` | ✓ | Delete session |
| `POST` | `/hints/{slug}` | ✓ | Next hint (cache → DB → LLM) |
| `GET` | `/hints/{slug}/stream` | ✓ | Next hint as SSE stream |
| `POST` | `/chat` | ✓ | Free-form DSA chat |
| `POST` | `/complexity` | ✓ | Analyse code complexity |
| `POST` | `/recommend` | ✓ | Personalised problem recommendations |
| `GET` | `/users/me` | ✓ | Current user profile |
| `PATCH` | `/users/me` | ✓ | Update profile |
| `POST` | `/users/me/solved/{slug}` | ✓ | Mark problem solved |
| `POST` | `/users/me/attempted/{slug}` | ✓ | Mark problem attempted |

Full interactive docs at `/docs` when running locally.

---

## RAG Eval

Install the evaluation dependencies with `pip install -r requirements-eval.txt` before running the harness.

```bash
python -m backend.rag.eval.run
# Options:
#   --no-hybrid          disable hybrid retrieval for this run
#   --no-query-transform disable query transformation
#   --retrieval-only     skip LLM scoring
#   --concurrency N      parallel eval workers (default 3)
#   --threshold F        override EVAL_FAITHFULNESS_THRESHOLD
```

Exit codes: `0` = passed, `1` = faithfulness below threshold, `2` = hard error.
Reports are written to `backend/rag/eval/reports/`.

---

## Data Pipeline

```bash
# Scrape and upload fresh problem data
python -m scraper.run

# Re-embed and index into Chroma
python -m ingestion.run

# Force re-ingest everything (ignores already-indexed check)
python -m ingestion.run --reingest

# Rebuild Chroma from scratch (backs up existing data first)
python scripts/rebuild_chroma.py
```

The scraper requires `LEETCODE_SESSION` (your LeetCode session cookie) in `.env`.

### Migrate an existing Chroma snapshot to Gemini

The bundled snapshot supports BM25 keyword retrieval immediately. To restore dense retrieval, re-embed its stored documents in a separate directory. The migration keeps document IDs and metadata and resumes by skipping vectors already written. Gemini rate limits can extend the rebuild. [Gemini embedding documentation](https://ai.google.dev/gemini-api/docs/embeddings)

```powershell
$env:CHROMA_PATH = "./build/chroma-gemini"
python -m scripts.migrate_chroma --source ./chroma_db --batch-size 100
python -m scripts.check_chroma
```

Once the migration finishes and validation passes, point the local API at the new directory. For Render, replace the deployed Chroma snapshot with the validated Gemini snapshot and redeploy. Keep the old snapshot as a backup. The `/health` response reports the active retrieval mode.

---

## Deployment

1. **Prepare MongoDB.** Use an Atlas database with the problem corpus that matches the Chroma snapshot and allow connections from the Render service. With the target `MONGO_URI` and database settings in your local environment, run `python scripts/create_indexes.py` once before accepting traffic. Use the scraper in the data pipeline section if the database still needs problem documents.
2. **Create the Render API from the repository-root Blueprint.** Supply `MONGO_URI`, `MONGO_DB_NAME`, `GEMINI_API_KEY`, `JWT_SECRET`, and `CORS_ORIGINS` in Render. Set `MONGO_DB_NAME` to the populated database and adjust `MONGO_PROBLEMS_COLLECTION` if it uses a custom collection. Use the frontend's planned HTTPS origin for CORS and keep the same JWT secret across redeploys to preserve sessions. Choose a different `GEMINI_MODEL_NAME` in Render if your key requires it. [Render Blueprint documentation](https://render.com/docs/blueprint-spec)
3. **Deploy the frontend in Vercel.** Import the same repository, select `frontend` as the root directory, and set `VITE_API_URL` to the Render API's HTTPS URL in the Production environment. The build uses `npm ci` and the SPA rewrite serves direct links such as `/login`. If Vercel assigns a different frontend domain, update `CORS_ORIGINS` in Render to match. Use comma-separated exact origins without trailing slashes for additional domains. [Vite on Vercel](https://vercel.com/docs/frameworks/frontend/vite)
4. **Verify the live deployment.** Request `https://<api-host>/health` and expect HTTP 200 with connected MongoDB and a nonempty Chroma collection. Open the frontend, register or sign in, load a problem, and request a hint or send a chat message to exercise Gemini.

The Render build checks that the bundled Chroma snapshot contains searchable text. When a Gemini index is installed, it also downloads unresolved Git LFS objects and verifies dense retrieval with a vector query. The API uses a single worker. The Blueprint disables the local reranker, and the semantic cache is optional. Add `REDIS_URL` with a vector-search-capable Redis endpoint to enable the Gemini-backed cache.

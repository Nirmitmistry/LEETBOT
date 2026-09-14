# LeetBot

A full-stack RAG-powered LeetCode assistant. It gives context-aware hints, complexity analysis, and personalised problem recommendations without handing you the answer.

The backend runs a production RAG pipeline over a 3,000+ problem dataset: hybrid BM25 + dense retrieval, query transformation (HyDE / multi-query), cross-encoder reranking with lost-in-the-middle mitigation, and a Redis semantic cache.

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
│  │    Dense leg  ──► Chroma cosine similarity (OpenAI embeds)    │   │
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
    hint_sessions)       OpenAI embeds)        cache)

─────────────────── Offline Pipelines ───────────────────

  scraper/               ingestion/
  fetch.py  ──►          chunker.py  ──►  Typed chunks
  clean.py  ──►          embedder.py ──►  OpenAI embeds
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
- Chroma (local) — vector store, OpenAI `text-embedding-3-small` (1536 dims)
- Google Gemini — LLM inference (hints, chat, complexity, recommendations)
- Redis + RedisVL — semantic response cache (HNSW per scope)
- `rank-bm25` — BM25 sparse retrieval
- `sentence-transformers` — local CrossEncoder reranker (`BAAI/bge-reranker-large`)
- LangChain (`langchain-google-genai`, `langchain-chroma`, `langchain-openai`)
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
│   ├── embedder.py           # OpenAI text-embedding-3-small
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

- Python 3.11+
- Node.js 18+
- MongoDB Atlas cluster
- OpenAI API key (embeddings)
- Google Gemini API key (LLM inference)
- Redis (local or cloud) — required for semantic cache

### 1. Clone and install

```bash
git clone <repo-url>
cd LEETBOT
pip install -r requirements.txt
cd frontend && npm install && cd ..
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

### 3. Run ingestion (first time only)

```bash
python -m ingestion.run
```

Chunks and embeds all problems into Chroma. On the OpenAI free tier, lower `INGESTION_BATCH_SIZE` to 10 if you hit rate limits.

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
| `OPENAI_API_KEY` | — | ✓ | OpenAI key — used for Chroma embeddings and semantic cache |
| `OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small` | | Embedding model (1536 dims) |
| `GEMINI_API_KEY` | — | ✓ | Gemini key — used for all LLM inference |
| `GEMINI_MODEL_NAME` | `gemini-2.0-flash` | | LLM model for hints, chat, complexity, recommendations |
| `JWT_SECRET` | — | ✓ | Random hex string |
| `JWT_EXPIRE_MINUTES` | `1440` | | Token TTL (24 hours) |
| `CORS_ORIGINS` | `http://localhost:5173` | | Comma-separated allowed origins |
| `CHROMA_PATH` | `./chroma_db` | | Local Chroma persistence directory |
| `CHROMA_COLLECTION` | `leetcode_chunks` | | Chroma collection name |
| `HYBRID_RETRIEVAL` | `true` | | Enable BM25 + dense fusion |
| `QUERY_TRANSFORM` | `true` | | Enable HyDE / multi-query expansion |
| `HYBRID_CANDIDATE_K` | `30` | | Total candidates after RRF fusion |
| `RERANKER_BACKEND` | `local` | | `local` (CrossEncoder) or `cohere` |
| `RERANKER_CANDIDATE_K` | `25` | | Candidates fetched from Chroma before reranking |
| `RERANKER_TOP_N` | `4` | | Documents kept after reranking |
| `RERANKER_THRESHOLD` | `-5.0` | | Min rerank score (local logits: use `-5.0`; Cohere: use `0.05`) |
| `RERANKER_LOCAL_MODEL` | `BAAI/bge-reranker-large` | | sentence-transformers CrossEncoder model |
| `COHERE_API_KEY` | — | | Required only when `RERANKER_BACKEND=cohere` |
| `REDIS_URL` | `redis://localhost:6379/0` | | Redis connection string |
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
| `GET` | `/problems/search` | — | Semantic search via Chroma |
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

---

## Deployment

### Backend — Render

`render.yaml` is included. Set the following as secrets in the Render dashboard:

- `MONGO_URI`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `JWT_SECRET`, `REDIS_URL`, `CORS_ORIGINS`

Start command:
```bash
uvicorn backend.main:app --host 0.0.0.0 --port $PORT
```

### Frontend — Vercel

Set root directory to `frontend` and add:

```
VITE_API_URL=https://your-backend.onrender.com
```

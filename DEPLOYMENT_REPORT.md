# LeetBot deployment report

The application now uses `GEMINI_API_KEY` for generation and embeddings. See [the Gemini migration instructions](README.md#migrate-an-existing-chroma-snapshot-to-gemini) to rebuild the bundled snapshot for dense retrieval. The existing snapshot supports keyword retrieval during the migration.

The Gemini migration was verified with a live query against a 500-document checkpoint and a Gemini cache embedding through RedisVL. Google rate-limited the full 15,866-document rebuild. The local checkpoint is in `build/gemini-migration/gemini`. With the bundled snapshot, an API smoke test returned healthy keyword search results with OpenAI imports blocked and MongoDB mocked.

## Updating the existing deployment

LeetBot is already deployed. Update the existing Render service and Vercel project with the latest GitHub commit. If both track `main` with automatic deploys enabled and already have the settings below, the push normally starts both deployments. Check each dashboard for a successful production deployment of the new commit. [Render deploys](https://render.com/docs/deploys) · [Vercel Git deployments](https://vercel.com/docs/git)

1. **Render API.** If the service uses the repository Blueprint, confirm that Render has synced [`render.yaml`](render.yaml). If it was created manually, update the existing service to match the Blueprint. Use the repository root, the Python runtime with Python 3.13, and `/health` as the health check path. Copy the build and start commands below. If auto-deploy is off, select **Manual Deploy → Deploy latest commit**. The **Restart service** action runs the commit already deployed. [Render Blueprints](https://render.com/docs/infrastructure-as-code) · [Render deploys](https://render.com/docs/deploys)

   ```bash
   # Build command
   python -m pip install -r requirements.txt && python -m scripts.check_chroma

   # Start command
   python -m uvicorn backend.main:app --host 0.0.0.0 --port $PORT --workers 1
   ```

2. **Render environment.** Confirm `MONGO_URI`, `MONGO_DB_NAME`, `GEMINI_API_KEY`, `JWT_SECRET`, and `CORS_ORIGINS`. Point MongoDB at the existing populated database, keep the current JWT secret to preserve sessions, and set CORS to the exact Vercel origin. Set `MONGO_PROBLEMS_COLLECTION` if your collection uses a custom name. For an existing Blueprint, enter any missing values marked `sync: false` in the service dashboard. [Render Blueprint environment variables](https://render.com/docs/blueprint-spec#setting-environment-variables)
3. **Vercel frontend.** Confirm the project root is `frontend`, the Node.js version is 24, and the build command in `frontend/vercel.json` targets the active API at `https://leetbot-api.onrender.com`. This command overrides the stale Vercel project variable. If a production build does not start automatically, use **Deployments → Create Deployment** and select `main` or the new commit. [Vercel builds](https://vercel.com/docs/builds) · [Vercel environment variables](https://vercel.com/docs/environment-variables)
4. **Live check.** Open the Render API's `/health` endpoint and expect HTTP 200 with MongoDB connected and a nonempty vector store. Then sign in through the frontend, load a problem, and request a hint or send a chat message to verify the credentials and integrations.

The bundled Chroma snapshot is reused during deployment. If your MongoDB corpus is already populated and indexed, the update needs only the application rebuilds. Run `python scripts/create_indexes.py` against the target database if its indexes are missing. Run ingestion when you need a new snapshot for a different corpus or embedding model.

## Changes delivered

| Area | Change |
| --- | --- |
| Render | Corrected the repository root and FastAPI entry point, pinned the Python 3.13 series, and configured one Uvicorn worker. |
| Chroma and MongoDB | Added a build-time vector query that checks the bundled snapshot and fetches unresolved Git LFS objects from the public repository. The API returns HTTP 503 when MongoDB, its problem corpus, or Chroma is unavailable. |
| Retrieval and models | Aligned the runtime dependencies with OpenAI embeddings and Gemini generation, updated Gemini response handling, and reduced retained BM25 data. The Render Blueprint keeps hybrid retrieval enabled and disables the optional local reranker. |
| Redis and evaluation | Made the semantic cache opt-in, aligned it with RedisVL's supported OpenAI vectorizer, and moved evaluation dependencies into a separate requirements file. |
| Vercel | Pinned Node.js 24, configured `npm ci`, preserved SPA deep links, and made the production build validate its backend URL. |
| Setup | Updated environment examples, the index and rebuild scripts, and the [deployment instructions](README.md#deployment). |

## Verification

- Frontend lint and production build passed. A missing backend URL or an HTTP URL on Vercel caused the build to fail as expected.
- Python dependencies resolved for Linux x86-64 on Python 3.13. The separate evaluation requirements also resolved.
- The bundled snapshot contained 15,866 vectors. Dense search, BM25 retrieval, and a public GitHub LFS download passed.
- The API returned HTTP 200 when ready and HTTP 503 when the problem corpus or MongoDB was unavailable. The CORS preflight passed with a configured frontend origin. These API checks used mocked MongoDB and a copy of the bundled Chroma snapshot.

The application was already hosted before these changes. Production dashboard settings and live MongoDB, OpenAI, Gemini, and Redis access were outside the local verification above.

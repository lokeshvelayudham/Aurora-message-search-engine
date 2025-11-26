# Aurora Message Search Engine

FastAPI-based search service on top of the public `/messages` endpoint described at https://november7-730026606190.europe-west1.run.app/docs#/default/get_messages_messages__get. The service downloads messages, indexes them in memory, and exposes `/search` with pagination.

## Quickstart (local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Open `http://127.0.0.1:8000/search?q=hello&limit=5` or `http://127.0.0.1:8000/docs`.

Environment knobs:
- `REFRESH_INTERVAL_SECONDS` (default 300): cadence for background refresh.
- `HTTP_TIMEOUT_SECONDS` (default 3): timeout for upstream requests.

## Container

```bash
docker build -t aurora-message-search .
docker run -p 8080:8080 aurora-message-search
```


## Tests

```bash
pip install -r requirements-dev.txt
pytest
```


## API

- `GET /search`: query params `q` (required), `skip` (default 0), `limit` (default 10). Returns `{ "total": int, "items": [...] }`.
- `GET /healthz`: lightweight health/readiness check with last refresh timestamp.

### Search behavior
The service lowercases and tokenizes `user_name` and `message` fields, ranks matches by token overlap with a small recency boost, and paginates results. All data is kept in memory for sub-100ms responses after warmup.

## Design notes (alternative approaches)

1. **In-memory index (current)**: pull all messages periodically and search tokens in Python. Ultra-low latency, no extra infrastructure. Best for modest data volumes.
2. **SQLite + FTS5**: persist upstream data into SQLite with a `contentless` FTS5 table; leverage `MATCH` queries for richer ranking (phrase search, BM25) while staying lightweight and deployable as a single container.
3. **Hosted search (Algolia/Meilisearch/OpenSearch)**: stream messages into a managed or sidecar search cluster for advanced ranking, typo-tolerance, filters, and near-instant incremental updates. Higher ops overhead and cost, but scalable.

## Hitting 30ms latency

- Keep the index hot: build once on startup and refresh incrementally with small deltas instead of full scans.
- Run close to the data source (same region) to minimize RTT; use an HTTP client with connection pooling and HTTP/2.
- Increase parallelism: precompute tokens, keep `uvicorn` workers small but numerous on a beefier instance, and pin CPU to avoid cold scheduling.
- Add a CDN/edge cache for repeated queries; cache popular query responses in-memory with a TTL.
- Avoid Python overhead for the hot path by using `orjson` for serialization and pydantic v2 or raw dicts for responses.

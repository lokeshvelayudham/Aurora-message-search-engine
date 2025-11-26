import asyncio
import contextlib
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Tuple

import httpx
from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


logger = logging.getLogger("aurora.search")
logging.basicConfig(level=logging.INFO)


DATA_SOURCE_URL = (
    "https://november7-730026606190.europe-west1.run.app/messages/"
)
REFRESH_INTERVAL_SECONDS = int(os.getenv("REFRESH_INTERVAL_SECONDS", "300"))
HTTP_TIMEOUT_SECONDS = float(os.getenv("HTTP_TIMEOUT_SECONDS", "3"))


def _tokenize(text: str) -> List[str]:
    """Lowercase/word tokenize for quick matching."""
    return re.findall(r"[a-z0-9]+", text.lower())


@dataclass
class IndexedMessage:
    payload: dict
    tokens: set


class Message(BaseModel):
    id: str
    user_id: str | None = None
    user_name: str | None = None
    timestamp: str | None = None
    message: str | None = None


class PaginatedSearchResponse(BaseModel):
    total: int = Field(..., description="Total number of matches")
    items: List[Message] = Field(..., description="Paginated results")


class MessageIndex:
    """Caches the upstream messages and enables fast in-memory search."""

    def __init__(self) -> None:
        self._messages: List[IndexedMessage] = []
        self._last_refreshed: datetime | None = None
        self._lock = asyncio.Lock()

    @property
    def last_refreshed(self) -> datetime | None:
        return self._last_refreshed

    async def refresh(self) -> None:
        """Fetch all messages from the upstream API and rebuild the index."""
        async with self._lock:
            messages: List[IndexedMessage] = []
            try:
                async with httpx.AsyncClient(
                    timeout=HTTP_TIMEOUT_SECONDS
                ) as client:
                    skip = 0
                    page_size = 500
                    while True:
                        # Pull messages in chunks to limit upstream payload size and latency.
                        params = {"skip": skip, "limit": page_size}
                        resp = await client.get(DATA_SOURCE_URL, params=params)
                        if resp.status_code != 200:
                            logger.warning(
                                "Upstream returned %s; keeping existing cache",
                                resp.status_code,
                            )
                            break
                        payload = resp.json()
                        items = payload.get("items", [])
                        for item in items:
                            text = f"{item.get('user_name','')} {item.get('message','')}"
                            messages.append(
                                IndexedMessage(
                                    payload=item,
                                    tokens=set(_tokenize(text)),
                                )
                            )
                        if not items or len(items) < page_size:
                            break
                        skip += page_size
                if messages:
                    self._messages = messages
                    self._last_refreshed = datetime.now(timezone.utc)
                    logger.info("Index refreshed with %s messages", len(messages))
                else:
                    logger.warning("Refresh skipped; cache left unchanged")
            except Exception as exc:
                logger.warning("Refresh failed; retaining existing cache: %s", exc)
                if not self._messages:
                    self._messages = []

    def search(
        self, query: str, skip: int = 0, limit: int = 10
    ) -> Tuple[int, List[dict]]:
        query_tokens = set(_tokenize(query))
        if not query_tokens:
            return 0, []

        scored: List[Tuple[float, dict]] = []
        for entry in self._messages:
            shared = query_tokens & entry.tokens
            if not shared:
                continue
            # Simple scoring: token overlap prioritized, then recency to keep the hot path fast.
            score = len(shared)
            ts = entry.payload.get("timestamp")
            if ts:
                try:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    score += (dt.timestamp() / 10_000_000)
                except ValueError:
                    pass
            scored.append((score, entry.payload))

        scored.sort(key=lambda x: x[0], reverse=True)
        total = len(scored)
        paged = [item for _, item in scored[skip : skip + limit]]
        return total, paged


index = MessageIndex()


async def _refresh_periodically() -> None:
    """Refresh the in-memory cache on a fixed cadence."""
    while True:
        await asyncio.sleep(REFRESH_INTERVAL_SECONDS)
        try:
            await index.refresh()
        except Exception as exc:  # noqa: BLE001
            # Fail silently to avoid crashing the service; next cycle will retry.
            logger.warning("Background refresh failed: %s", exc)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    await index.refresh()
    refresh_task: asyncio.Task | None = None
    if REFRESH_INTERVAL_SECONDS > 0:
        refresh_task = asyncio.create_task(_refresh_periodically())
    try:
        yield
    finally:
        if refresh_task:
            refresh_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await refresh_task


app = FastAPI(title="Aurora Message Search", lifespan=lifespan)


@app.get("/healthz")
async def health() -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "last_refreshed": index.last_refreshed.isoformat()
            if index.last_refreshed
            else None,
        }
    )


@app.get(
    "/search",
    response_model=PaginatedSearchResponse,
    summary="Search messages by text",
)
async def search_messages(
    q: str = Query(..., min_length=1, description="Full text query string"),
    skip: int = Query(0, ge=0, le=10_000),
    limit: int = Query(10, ge=1, le=200),
) -> PaginatedSearchResponse:
    total, items = index.search(query=q, skip=skip, limit=limit)
    return PaginatedSearchResponse(total=total, items=items)

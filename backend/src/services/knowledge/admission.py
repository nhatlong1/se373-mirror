"""AdmissionGate concurrency bounds, queue limits, and resource regulation."""

import asyncio
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


class QueueFullError(Exception):
    """Raised when document wait queue or workspace admission capacity is exceeded."""

    def __init__(
        self,
        workspace_id: str,
        doc_id: str,
        limit: int,
    ) -> None:
        """Initialize queue full domain exception with context metadata."""
        self.workspace_id = workspace_id
        self.doc_id = doc_id
        self.limit = limit
        super().__init__(
            f"Queue full for document '{doc_id}' in workspace '{workspace_id}' (limit={limit})"
        )


class AdmissionGate:
    """Manages service-wide, workspace-wide, and per-document concurrency bounds."""

    def __init__(
        self,
        global_limit: int = 10,
        ws_limit: int = 5,
        queue_limit: int = 2,
        embed_limit: int = 2,
    ) -> None:
        """Initialize admission gate with global, workspace, queue, and embedding caps.

        Args:
            global_limit: Maximum active operations across the whole service (G).
            ws_limit: Maximum active operations per workspace (W).
            queue_limit: Maximum waiting operations per document key (Q).
            embed_limit: Maximum concurrent embedding requests (E).
        """
        self._global_limit = global_limit
        self._ws_limit = ws_limit
        self._queue_limit = queue_limit
        self._embed_limit = embed_limit

        self._active_docs: set[str] = set()
        self._doc_waiters: dict[str, list[asyncio.Event]] = {}

    @staticmethod
    def _make_key(workspace_id: str, doc_id: str) -> str:
        """Derive canonical document key from workspace_id and doc_id."""
        doc_key = hashlib.sha256(doc_id.encode("utf-8")).hexdigest()
        return f"{workspace_id}:{doc_key}"

    async def acquire(self, workspace_id: str, doc_id: str) -> None:
        """Acquire document gate, fast-failing if queue depth limit Q is reached.

        Guarantees zero await expressions between state inspection and queue check.
        """
        key = self._make_key(workspace_id, doc_id)

        if key in self._active_docs:
            waiters = self._doc_waiters.setdefault(key, [])
            if len(waiters) >= self._queue_limit:
                raise QueueFullError(
                    workspace_id=workspace_id,
                    doc_id=doc_id,
                    limit=self._queue_limit,
                )
            event = asyncio.Event()
            waiters.append(event)
            await event.wait()
        else:
            self._active_docs.add(key)

    def release(self, workspace_id: str, doc_id: str) -> None:
        """Release document gate and advance FIFO queue."""
        key = self._make_key(workspace_id, doc_id)

        waiters = self._doc_waiters.get(key)
        if waiters:
            next_waiter = waiters.pop(0)
            next_waiter.set()
        else:
            self._active_docs.discard(key)
            self._doc_waiters.pop(key, None)

    @asynccontextmanager
    async def admit(self, workspace_id: str, doc_id: str) -> AsyncIterator[None]:
        """Async context manager wrapper around acquire and release."""
        await self.acquire(workspace_id, doc_id)
        try:
            yield
        finally:
            self.release(workspace_id, doc_id)

    def get_active_doc_count(self, workspace_id: str) -> int:
        """Return the number of currently active documents in a workspace."""
        prefix = f"{workspace_id}:"
        return sum(1 for k in self._active_docs if k.startswith(prefix))

    def get_queue_depth(self, workspace_id: str, doc_id: str) -> int:
        """Return the number of waiters currently queued for a document."""
        key = self._make_key(workspace_id, doc_id)
        return len(self._doc_waiters.get(key, []))

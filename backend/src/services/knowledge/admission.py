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

        self.G = asyncio.Semaphore(global_limit)
        self.E = asyncio.Semaphore(embed_limit)
        self._ws_semaphores: dict[str, asyncio.Semaphore] = {}

        self._active_docs: set[str] = set()
        self._doc_waiters: dict[str, list[asyncio.Event]] = {}

    @staticmethod
    def _make_key(workspace_id: str, doc_id: str) -> str:
        """Derive canonical document key from workspace_id and doc_id."""
        doc_key = hashlib.sha256(doc_id.encode("utf-8")).hexdigest()
        return f"{workspace_id}:{doc_key}"

    def _get_ws_semaphore(self, workspace_id: str) -> asyncio.Semaphore:
        """Retrieve or initialize the semaphore for a given workspace."""
        if workspace_id not in self._ws_semaphores:
            self._ws_semaphores[workspace_id] = asyncio.Semaphore(self._ws_limit)
        return self._ws_semaphores[workspace_id]

    def _release_doc_gate(self, key: str) -> None:
        """Advance document gate FIFO waiter or free active document key."""
        waiters = self._doc_waiters.get(key)
        if waiters:
            next_waiter = waiters.pop(0)
            next_waiter.set()
        else:
            self._active_docs.discard(key)
            self._doc_waiters.pop(key, None)

    async def acquire(self, workspace_id: str, doc_id: str) -> None:
        """Acquire document gate, workspace slot, and global slot in strict order.

        Order:
            1. Document Gate (zero await between check and queue enqueue).
            2. Workspace Slot (Semaphore(W)).
            3. Global Slot (Semaphore(G)).
        """
        key = self._make_key(workspace_id, doc_id)

        # 1. Document Gate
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
            try:
                await event.wait()
            except asyncio.CancelledError:
                if event in waiters:
                    waiters.remove(event)
                raise
        else:
            self._active_docs.add(key)

        doc_acquired = True
        ws_acquired = False
        try:
            # 2. Workspace Slot
            ws_sem = self._get_ws_semaphore(workspace_id)
            await ws_sem.acquire()
            ws_acquired = True

            # 3. Global Slot
            await self.G.acquire()
        except (Exception, asyncio.CancelledError):
            if ws_acquired:
                self._get_ws_semaphore(workspace_id).release()
            if doc_acquired:
                self._release_doc_gate(key)
            raise

    def release(self, workspace_id: str, doc_id: str) -> None:
        """Release global slot, workspace slot, and advance document gate in reverse order."""
        key = self._make_key(workspace_id, doc_id)

        # Release in reverse order: G, then W, then document gate
        self.G.release()
        if workspace_id in self._ws_semaphores:
            self._ws_semaphores[workspace_id].release()
        self._release_doc_gate(key)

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

    def get_active_workspace_count(self, workspace_id: str) -> int:
        """Return the number of active operations currently in flight in a workspace."""
        sem = self._ws_semaphores.get(workspace_id)
        if sem is None:
            return 0
        return self._ws_limit - sem._value

    def get_active_global_count(self) -> int:
        """Return the number of active operations currently in flight across the service."""
        return self._global_limit - self.G._value

    @asynccontextmanager
    async def admit_directory(
        self,
        workspace_id: str,
        parent_id: str,
    ) -> AsyncIterator["DirectoryAdmissionSession"]:
        """Claim 1 shadow slot in workspace and yield a DirectoryAdmissionSession."""
        ws_sem = self._get_ws_semaphore(workspace_id)
        await ws_sem.acquire()
        session = DirectoryAdmissionSession(self, workspace_id, parent_id)
        try:
            yield session
        finally:
            await session._close()


class DirectoryAdmissionSession:
    """Manages child task admission under a directory task with a swappable shadow slot."""

    def __init__(
        self,
        gate: AdmissionGate,
        workspace_id: str,
        parent_id: str,
    ) -> None:
        """Initialize directory admission session."""
        self._gate = gate
        self._workspace_id = workspace_id
        self._parent_id = parent_id
        self._shadow_slot_held = True
        self._active_children_count = 0
        self._child_limit_sem = asyncio.Semaphore(gate._ws_limit)
        self._swap_lock = asyncio.Lock()

    async def acquire_child(self, doc_id: str) -> None:
        """Acquire child admission: doc gate, child limit, swappable shadow/expanded slot, global slot."""
        # 1. Document Gate (zero await between check and queue enqueue)
        key = self._gate._make_key(self._workspace_id, doc_id)
        if key in self._gate._active_docs:
            waiters = self._gate._doc_waiters.setdefault(key, [])
            if len(waiters) >= self._gate._queue_limit:
                raise QueueFullError(
                    workspace_id=self._workspace_id,
                    doc_id=doc_id,
                    limit=self._gate._queue_limit,
                )
            event = asyncio.Event()
            waiters.append(event)
            try:
                await event.wait()
            except asyncio.CancelledError:
                if event in waiters:
                    waiters.remove(event)
                raise
        else:
            self._gate._active_docs.add(key)

        doc_acquired = True
        child_sem_acquired = False
        ws_expanded = False
        try:
            # 2. Bounded concurrency up to W children within the directory
            await self._child_limit_sem.acquire()
            child_sem_acquired = True

            # 3. Workspace capacity check with shadow slot swapping
            async with self._swap_lock:
                if self._shadow_slot_held:
                    self._shadow_slot_held = False
                    self._active_children_count += 1
                else:
                    ws_sem = self._gate._get_ws_semaphore(self._workspace_id)
                    await ws_sem.acquire()
                    ws_expanded = True
                    self._active_children_count += 1

            # 4. Global Slot
            await self._gate.G.acquire()
        except (Exception, asyncio.CancelledError):
            if ws_expanded:
                self._gate._get_ws_semaphore(self._workspace_id).release()
                async with self._swap_lock:
                    self._active_children_count -= 1
            elif child_sem_acquired and not self._shadow_slot_held:
                async with self._swap_lock:
                    self._active_children_count -= 1
                    if self._active_children_count == 0:
                        self._shadow_slot_held = True
            if child_sem_acquired:
                self._child_limit_sem.release()
            if doc_acquired:
                self._gate._release_doc_gate(key)
            raise

    async def release_child(self, doc_id: str) -> None:
        """Release child resources: global slot, workspace slot/shadow reclaim, child limit, doc gate."""
        key = self._gate._make_key(self._workspace_id, doc_id)

        # 1. Global Slot
        self._gate.G.release()

        # 2. Workspace capacity: reclaim shadow slot or release expanded slot
        async with self._swap_lock:
            self._active_children_count -= 1
            if self._active_children_count == 0:
                self._shadow_slot_held = True
            else:
                self._gate._get_ws_semaphore(self._workspace_id).release()

        # 3. Child concurrency permit
        self._child_limit_sem.release()

        # 4. Document Gate
        self._gate._release_doc_gate(key)

    @asynccontextmanager
    async def admit_child(self, doc_id: str) -> AsyncIterator[None]:
        """Context manager for acquiring and releasing a directory child task."""
        await self.acquire_child(doc_id)
        try:
            yield
        finally:
            await self.release_child(doc_id)

    async def _close(self) -> None:
        """Close directory session and release the shadow slot if held."""
        async with self._swap_lock:
            if self._shadow_slot_held:
                self._gate._get_ws_semaphore(self._workspace_id).release()
                self._shadow_slot_held = False

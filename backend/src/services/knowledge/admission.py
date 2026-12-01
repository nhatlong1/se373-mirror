"""AdmissionGate concurrency bounds, queue limits, and resource regulation."""

import asyncio
import hashlib
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)


class QueueFullError(Exception):
    """Raised when document wait queue or workspace admission capacity is exceeded."""

    def __init__(
        self,
        workspace_id: str,
        doc_id: str,
        limit: int,
    ) -> None:
        """Initialize queue full domain exception with context metadata.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Document identifier whose admission was rejected.
            limit: Queue capacity that was exceeded.
        """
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

        self._active_global = 0
        self._global_waiters: dict[str, list[asyncio.Event]] = {}
        self._ws_waiter_order: list[str] = []

        self.embed_semaphore = asyncio.Semaphore(embed_limit)
        self._ws_semaphores: dict[str, asyncio.Semaphore] = {}
        self._active_ws_slots: dict[str, int] = {}
        self._ws_waiters: dict[str, list[object]] = {}

        self._active_docs: set[str] = set()
        self._doc_waiters: dict[str, list[asyncio.Event]] = {}
        self._active_directories: dict[str, DirectoryAdmissionSession] = {}

    @property
    def embed_limit(self) -> int:
        """Expose embedding concurrency limit for inspection.

        Returns:
            Maximum concurrent embedding requests permitted.
        """
        return self._embed_limit

    @property
    def workspace_limit(self) -> int:
        """Expose workspace concurrency limit for inspection.

        Returns:
            Maximum active operations permitted per workspace.
        """
        return self._ws_limit

    @property
    def queue_limit(self) -> int:
        """Expose per-document wait queue depth limit for inspection.

        Returns:
            Maximum waiting operations permitted per document.
        """
        return self._queue_limit

    @property
    def global_limit(self) -> int:
        """Expose global capacity limit for inspection.

        Returns:
            Maximum active operations across the whole service.
        """
        return self._global_limit

    @property
    def G(self) -> int:
        """Deprecated alias for global_limit.

        Returns:
            Maximum active operations across the whole service.
        """
        return self._global_limit

    @property
    def E(self) -> asyncio.Semaphore:
        """Deprecated alias for embed_semaphore.

        Returns:
            asyncio.Semaphore regulating concurrent embedding calls.
        """
        return self.embed_semaphore

    @staticmethod
    def _make_key(workspace_id: str, doc_id: str) -> str:
        """Derive canonical document key from workspace_id and doc_id.

        Args:
            workspace_id: Tenant workspace identifier.
            doc_id: Document identifier to hash.

        Returns:
            Canonical key combining the workspace and a SHA-256 document digest.
        """
        doc_key = hashlib.sha256(doc_id.encode("utf-8")).hexdigest()
        return f"{workspace_id}:{doc_key}"

    def _get_ws_semaphore(self, workspace_id: str) -> asyncio.Semaphore:
        """Retrieve or initialize the semaphore for a given workspace.

        Args:
            workspace_id: Tenant workspace identifier.

        Returns:
            Semaphore governing concurrency for the workspace.
        """
        if workspace_id not in self._ws_semaphores:
            self._ws_semaphores[workspace_id] = asyncio.Semaphore(self._ws_limit)
        return self._ws_semaphores[workspace_id]

    async def _acquire_ws_slot(self, workspace_id: str) -> None:
        """Acquire a workspace concurrency slot and update active slot tracking.

        Args:
            workspace_id: Tenant workspace identifier.
        """
        ws_sem = self._get_ws_semaphore(workspace_id)
        await ws_sem.acquire()
        self._active_ws_slots[workspace_id] = (
            self._active_ws_slots.get(workspace_id, 0) + 1
        )

    def _release_ws_slot(self, workspace_id: str) -> None:
        """Release a workspace concurrency slot and update active slot tracking.

        Args:
            workspace_id: Tenant workspace identifier.
        """
        if workspace_id in self._ws_semaphores:
            self._ws_semaphores[workspace_id].release()
        current = self._active_ws_slots.get(workspace_id, 0)
        if current <= 1:
            self._active_ws_slots.pop(workspace_id, None)
        else:
            self._active_ws_slots[workspace_id] = current - 1

    async def _acquire_document_gate(self, workspace_id: str, doc_id: str) -> str:
        """Acquire the document gate ensuring FIFO ordering and queue bounds.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the document.

        Returns:
            The canonical key for the document gate.

        Raises:
            QueueFullError: If the document wait queue is full.
            asyncio.CancelledError: If waiting on the document gate was cancelled.
        """
        key = self._make_key(workspace_id, doc_id)
        if key in self._active_docs:
            waiters = self._doc_waiters.setdefault(key, [])
            if len(waiters) >= self._queue_limit:
                logger.warning(
                    "Admission queue full for doc_id='%s' in workspace='%s' (limit=%d)",
                    doc_id,
                    workspace_id,
                    self._queue_limit,
                )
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
        return key

    def _release_document_gate(self, workspace_id: str, doc_id: str) -> None:
        """Advance document gate FIFO waiter or free active document key.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the document.
        """
        key = self._make_key(workspace_id, doc_id)
        self._release_doc_gate(key)

    def _release_doc_gate(self, key: str) -> None:
        """Advance document gate FIFO waiter or free active document key.

        Args:
            key: Canonical document key returned by `_make_key`.
        """
        waiters = self._doc_waiters.get(key)
        if waiters:
            next_waiter = waiters.pop(0)
            next_waiter.set()
        else:
            self._active_docs.discard(key)
            self._doc_waiters.pop(key, None)

    async def _acquire_global(self, workspace_id: str) -> None:
        """Acquire a global concurrency slot with fair cross-workspace scheduling.

        Args:
            workspace_id: Tenant workspace identifier joining the fair-share queue.

        Raises:
            asyncio.CancelledError: If waiting for the global slot was cancelled.
        """
        if self._active_global < self._global_limit and not self._ws_waiter_order:
            self._active_global += 1
            return

        waiters = self._global_waiters.setdefault(workspace_id, [])
        event = asyncio.Event()
        waiters.append(event)
        if workspace_id not in self._ws_waiter_order:
            self._ws_waiter_order.append(workspace_id)

        try:
            await event.wait()
        except asyncio.CancelledError:
            if event in waiters:
                waiters.remove(event)
                if not waiters:
                    self._global_waiters.pop(workspace_id, None)
                    if workspace_id in self._ws_waiter_order:
                        self._ws_waiter_order.remove(workspace_id)
            elif event.is_set():
                self._release_global()
            raise

    def _release_global(self) -> None:
        """Release global slot, rotating fair-share access to the next waiting workspace."""
        while self._ws_waiter_order:
            next_ws = self._ws_waiter_order.pop(0)
            waiters = self._global_waiters.get(next_ws)
            if waiters:
                next_event = waiters.pop(0)
                if waiters:
                    self._ws_waiter_order.append(next_ws)
                else:
                    self._global_waiters.pop(next_ws, None)
                next_event.set()
                return

        self._active_global = max(0, self._active_global - 1)

    def can_admit(self, workspace_id: str, doc_id: str | None = None) -> bool:
        """Return True if workspace and document queues have available capacity without acquiring permits.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Optional normalized path or identifier of the document.

        Returns:
            True if both workspace and document wait queues have capacity, False otherwise.
        """
        ws_waiters = self._ws_waiters.get(workspace_id, [])
        if len(ws_waiters) >= self._ws_limit:
            return False
        if doc_id:
            key = self._make_key(workspace_id, doc_id)
            if key in self._active_docs:
                doc_waiters = self._doc_waiters.get(key, [])
                if len(doc_waiters) >= self._queue_limit:
                    return False
        return True

    async def acquire(self, workspace_id: str, doc_id: str) -> None:
        """Acquire document gate, workspace slot, and global slot in strict order.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the target document.

        Raises:
            QueueFullError: If the document's wait queue or workspace queue has reached capacity.
            asyncio.CancelledError: If admission was cancelled while waiting.
        """
        # Workspace wait queue saturation fast-fail before holding document gate or slots
        ws_waiters = self._ws_waiters.setdefault(workspace_id, [])
        if len(ws_waiters) >= self._ws_limit:
            logger.warning(
                "Workspace admission queue full for doc_id='%s' in workspace='%s' (limit=%d)",
                doc_id,
                workspace_id,
                self._ws_limit,
            )
            raise QueueFullError(
                workspace_id=workspace_id,
                doc_id=doc_id,
                limit=self._ws_limit,
            )

        waiter_token = object()
        ws_waiters.append(waiter_token)
        doc_acquired = False
        ws_acquired = False
        key = None
        try:
            # 1. Document Gate
            key = await self._acquire_document_gate(workspace_id, doc_id)
            doc_acquired = True

            # 2. Workspace Slot
            await self._acquire_ws_slot(workspace_id)
            ws_acquired = True
            logger.debug(
                "Admission acquired for doc_id='%s' in workspace='%s'",
                doc_id,
                workspace_id,
            )

            # Successfully acquired workspace slot; no longer waiting in workspace queue
            if waiter_token in ws_waiters:
                ws_waiters.remove(waiter_token)
                if not ws_waiters:
                    self._ws_waiters.pop(workspace_id, None)

            # 3. Global Slot
            await self._acquire_global(workspace_id)
        except (Exception, asyncio.CancelledError):
            if waiter_token in ws_waiters:
                ws_waiters.remove(waiter_token)
                if not ws_waiters:
                    self._ws_waiters.pop(workspace_id, None)
            if ws_acquired:
                self._release_ws_slot(workspace_id)
            if doc_acquired and key is not None:
                self._release_doc_gate(key)
            raise

    def release(self, workspace_id: str, doc_id: str) -> None:
        """Release global slot, workspace slot, and advance document gate in reverse order.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the target document.
        """
        # Release in reverse order: G, then W, then document gate
        self._release_global()
        self._release_ws_slot(workspace_id)
        self._release_document_gate(workspace_id, doc_id)

    @asynccontextmanager
    async def admit(self, workspace_id: str, doc_id: str) -> AsyncGenerator[None, None]:
        """Async context manager wrapper around acquire and release.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the target document.

        Yields:
            None within the admitted critical section.

        Raises:
            QueueFullError: If the document's wait queue has reached capacity.
            asyncio.CancelledError: If admission was cancelled while waiting.
        """
        await self.acquire(workspace_id, doc_id)
        try:
            yield
        finally:
            self.release(workspace_id, doc_id)

    def is_active(self, workspace_id: str, doc_id: str) -> bool:
        """Check if a specific document is currently undergoing active processing in this workspace.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the document.

        Returns:
            True if document is actively admitted and executing, False otherwise.
        """
        return self._make_key(workspace_id, doc_id) in self._active_docs

    def get_active_doc_count(self, workspace_id: str) -> int:
        """Return the number of currently active documents in a workspace.

        Args:
            workspace_id: Unique identifier of the tenant workspace.

        Returns:
            Number of documents currently undergoing active processing in this workspace.
        """
        prefix = f"{workspace_id}:"
        return sum(1 for k in self._active_docs if k.startswith(prefix))

    def get_queue_depth(self, workspace_id: str, doc_id: str) -> int:
        """Return the number of waiters currently queued for a document.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            doc_id: Normalized path or identifier of the document.

        Returns:
            Count of waiting operations currently enqueued for this document.
        """
        key = self._make_key(workspace_id, doc_id)
        return len(self._doc_waiters.get(key, []))

    def get_workspace_queue_depth(self, workspace_id: str) -> int:
        """Return the number of waiters currently queued in a workspace.

        Args:
            workspace_id: Unique identifier of the tenant workspace.

        Returns:
            Count of waiting operations currently enqueued for this workspace.
        """
        return len(self._ws_waiters.get(workspace_id, []))

    def get_active_workspace_count(self, workspace_id: str) -> int:
        """Return the number of active operations currently in flight in a workspace.

        Args:
            workspace_id: Unique identifier of the tenant workspace.

        Returns:
            Number of active operations currently in flight in the workspace.
        """
        return self._active_ws_slots.get(workspace_id, 0)

    def get_active_global_count(self) -> int:
        """Return the number of active operations currently in flight across the service.

        Returns:
            Count of total active operations across all workspaces.
        """
        return self._active_global

    @asynccontextmanager
    async def admit_directory(
        self,
        workspace_id: str,
        parent_id: str,
    ) -> AsyncGenerator["DirectoryAdmissionSession", None]:
        """Claim 1 shadow slot in workspace and yield a DirectoryAdmissionSession.

        Args:
            workspace_id: Unique identifier of the tenant workspace.
            parent_id: Operation identifier of the directory parent.

        Yields:
            The active DirectoryAdmissionSession for child management.
        """
        await self._acquire_ws_slot(workspace_id)
        session = DirectoryAdmissionSession(self, workspace_id, parent_id)
        self._active_directories[parent_id] = session
        try:
            yield session
        finally:
            self._active_directories.pop(parent_id, None)
            await session._close()

    def cancel_directory(self, parent_id: str) -> bool:
        """Cancel an active directory admission session if present.

        Args:
            parent_id: Operation identifier of the directory parent to cancel.

        Returns:
            True if the directory session was found and cancelled, False otherwise.
        """
        session = self._active_directories.get(parent_id)
        if session is not None:
            session.cancel()
            return True
        return False


class DirectoryAdmissionSession:
    """Manages child task admission under a directory task with a swappable shadow slot."""

    def __init__(
        self,
        gate: AdmissionGate,
        workspace_id: str,
        parent_id: str,
    ) -> None:
        """Initialize directory admission session.

        Args:
            gate: Parent AdmissionGate managing service concurrency.
            workspace_id: Workspace identifier for this directory operation.
            parent_id: Operation identifier of the directory parent.
        """
        self._gate = gate
        self._workspace_id = workspace_id
        self._parent_id = parent_id
        self._cancelled = False
        self._shadow_slot_held = True
        self._active_children_count = 0
        self._waiting_children_count = 0
        self._child_limit_sem = asyncio.Semaphore(gate._ws_limit)
        self._swap_lock = asyncio.Lock()

    @property
    def active_children_count(self) -> int:
        """Return number of currently active child operations.

        Returns:
            Count of active child operations in this directory session.
        """
        return self._active_children_count

    @property
    def shadow_slot_held(self) -> bool:
        """Return whether the shadow slot is currently held by this session.

        Returns:
            True while the session retains its parent workspace slot.
        """
        return self._shadow_slot_held

    @property
    def is_cancelled(self) -> bool:
        """Return whether this directory session has been cancelled.

        Returns:
            True if cooperative cancellation has been signalled, False otherwise.
        """
        return self._cancelled

    def cancel(self) -> None:
        """Signal cooperative cancellation for this directory session."""
        self._cancelled = True

    async def acquire_child(self, doc_id: str) -> None:
        """Acquire child admission: doc gate, child limit, swappable shadow/expanded slot, global slot.

        Args:
            doc_id: Normalized path or identifier of the child document.

        Raises:
            QueueFullError: If the document's wait queue has reached capacity.
            asyncio.CancelledError: If the directory operation has been cancelled.
        """
        if self._cancelled:
            raise asyncio.CancelledError(
                f"Directory operation '{self._parent_id}' was cancelled"
            )

        # 1. Document Gate (zero await between check and queue enqueue)
        key = await self._gate._acquire_document_gate(self._workspace_id, doc_id)

        doc_gate_key = key
        child_sem_acquired = False
        held_shadow = False
        ws_expanded = False
        is_waiting_ws = False

        try:
            # 2. Bounded concurrency up to W children within the directory
            await self._child_limit_sem.acquire()
            child_sem_acquired = True
            if self._cancelled:
                raise asyncio.CancelledError(
                    f"Directory operation '{self._parent_id}' was cancelled"
                )

            # 3. Workspace capacity check with shadow slot swapping
            # Synchronous state check inside _swap_lock
            async with self._swap_lock:
                if self._cancelled:
                    raise asyncio.CancelledError(
                        f"Directory operation '{self._parent_id}' was cancelled"
                    )
                if self._shadow_slot_held:
                    self._shadow_slot_held = False
                    self._active_children_count += 1
                    held_shadow = True
                else:
                    self._waiting_children_count += 1
                    is_waiting_ws = True

            # If expanding slot, await semaphore OUTSIDE _swap_lock to prevent deadlock!
            if not held_shadow:
                await self._gate._acquire_ws_slot(self._workspace_id)
                ws_expanded = True
                async with self._swap_lock:
                    is_waiting_ws = False
                    self._waiting_children_count = max(
                        0, self._waiting_children_count - 1
                    )
                    self._active_children_count += 1

            # 4. Global Slot with fair scheduling
            await self._gate._acquire_global(self._workspace_id)
        except (Exception, asyncio.CancelledError):
            if ws_expanded:
                async with self._swap_lock:
                    if not is_waiting_ws:
                        self._active_children_count = max(
                            0, self._active_children_count - 1
                        )
                    else:
                        self._waiting_children_count = max(
                            0, self._waiting_children_count - 1
                        )

                    if (
                        self._active_children_count == 0
                        and self._waiting_children_count == 0
                    ):
                        self._shadow_slot_held = True
                    else:
                        self._gate._release_ws_slot(self._workspace_id)
            elif held_shadow:
                async with self._swap_lock:
                    self._active_children_count = max(
                        0, self._active_children_count - 1
                    )
                    if (
                        self._active_children_count == 0
                        and self._waiting_children_count == 0
                    ):
                        self._shadow_slot_held = True
                    else:
                        self._gate._release_ws_slot(self._workspace_id)
            elif is_waiting_ws:
                async with self._swap_lock:
                    self._waiting_children_count = max(
                        0, self._waiting_children_count - 1
                    )

            if child_sem_acquired:
                self._child_limit_sem.release()
            if doc_gate_key is not None:
                self._gate._release_doc_gate(doc_gate_key)
            raise

    async def release_child(self, doc_id: str) -> None:
        """Release child resources: global slot, workspace slot/shadow reclaim, child limit, doc gate.

        Args:
            doc_id: Normalized path or identifier of the child document.
        """
        # 1. Global Slot
        self._gate._release_global()

        # 2. Workspace capacity: reclaim shadow slot or release expanded slot
        async with self._swap_lock:
            self._active_children_count = max(0, self._active_children_count - 1)
            if self._active_children_count == 0 and self._waiting_children_count == 0:
                self._shadow_slot_held = True
            else:
                self._gate._release_ws_slot(self._workspace_id)

        # 3. Child concurrency permit
        self._child_limit_sem.release()

        # 4. Document Gate
        self._gate._release_document_gate(self._workspace_id, doc_id)

    @asynccontextmanager
    async def admit_child(self, doc_id: str) -> AsyncGenerator[None, None]:
        """Context manager for acquiring and releasing a directory child task.

        Args:
            doc_id: Normalized path or identifier of the child document.

        Yields:
            None within the admitted child critical section.

        Raises:
            QueueFullError: If the document's wait queue has reached capacity.
            asyncio.CancelledError: If the directory operation has been cancelled.
        """
        await self.acquire_child(doc_id)
        try:
            yield
        finally:
            await self.release_child(doc_id)

    async def _close(self) -> None:
        """Close directory session and release the shadow slot if held."""
        async with self._swap_lock:
            if self._shadow_slot_held:
                self._gate._release_ws_slot(self._workspace_id)
                self._shadow_slot_held = False

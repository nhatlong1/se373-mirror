# Directory Task Shadow Slot and Fair Cross-Workspace Scheduling

## Context
When ingesting an entire directory of documents, naive concurrency management leads to deadlocks or starvation:
1. If a Directory Task is an abstract job that does not occupy a workspace slot, incoming single-file requests can fill the workspace's $W$ capacity, deadlocking the directory job because it cannot spawn children.
2. If a Directory Task occupies a hard slot while its children also occupy slots, the previous problem is not solved.
3. If one workspace uploads hundreds of documents, it could greedily exhaust global concurrency $G$ and embedding capacity $E$, starving other workspaces from making progress.
4. If child tasks acquire workspace concurrency permits before clearing their document gate, tasks blocked on busy documents starve other child tasks and deadlock subsequent queue depth checks.

## Decision
1. **Intra-Workspace FIFO & Swappable Shadow Slot**:
   - Within each workspace, operations queue in strict FIFO order.
   - When a Directory Task reaches the head of a workspace queue, it claims 1 swappable "shadow slot" in $W$.
   - This blocks new external operations from stealing workspace capacity while allowing the Directory Task to swap its shadow slot and expand dynamically up to the remaining slots of $W$ for its child tasks.
   - When $W=1$, the first child swaps into the shadow slot without acquiring an extra permit; upon completion, the shadow slot is reclaimed until the directory session finishes.

2. **Strict Acquisition Hierarchy and Anti-Deadlock Invariant**:
   - Child tasks must strictly acquire resources in this order:
     1. **Document Gate First**: Checked immediately with zero `await`. If busy, queues on an event without holding any child concurrency permits or workspace slots. If queue depth $\ge Q$, raises `QueueFullError` immediately.
     2. **Child Concurrency Permit Second**: Concurrency limit within the workspace ($W$) is claimed only after the document gate is granted.
     3. **Workspace Shadow / Expanded Slot Third**: Swaps into the shadow slot (if available) or acquires from the workspace semaphore.
     4. **Global Slot Fourth**: Fair cross-workspace slot allocation.
   - *Core Invariant*: A task waiting on a busy document gate must never hold scarce concurrency permits or workspace capacity. Releasing occurs in strict reverse order.

3. **Cross-Workspace Round-Robin Fair Scheduling**:
   - Global concurrency $G$ is scheduled across workspaces using Deficit Round-Robin / Workspace Round-Robin (quantum = 1 global slot).
   - Pending global requests are partitioned into per-workspace wait queues (`_global_waiters`), and active workspaces are scheduled via a FIFO rotation queue (`_ws_waiter_order`).
   - When a global slot is released, the scheduler pops the workspace at the head of the rotation queue, services its oldest waiter, and moves that workspace to the back of the queue if it still has pending requests.
   - This guarantees that a 100-file batch in Workspace A cannot starve single-file requests in Workspace B.

4. **Cooperative Cancellation & Organic No-Op**:
   - An atomic cancellation flag is maintained on the directory admission session.
   - Cancelling a directory task marks un-admitted children in the producer queue as `SKIPPED`.
   - Admitted in-flight children continue execution and land safely.
   - Files whose content hash matches the active or latest version organically resolve to `UNCHANGED` at stage `ACCEPTED` and release their admission slots immediately without consuming chunking, embedding, or storage writes.

## Consequences
- Guaranteed deadlock-free batch processing within workspaces, even when $W=1$.
- Strict tenant isolation and fair resource sharing under multi-tenant load.
- Single-file operations waiting on a document do not block independent files in the same directory.
- Seamless no-op resolution for repeated directory uploads without duplicating hash-verification logic.

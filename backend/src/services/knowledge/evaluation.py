"""Evaluation harness, metrics, and dataset loaders for Knowledge Service hybrid query."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from core.base_schema import BaseSchema
from services.knowledge.schemas import KnowledgeQueryResult, QueryStatus, RetrievedChunk


class ChatMessage(BaseSchema):
    """A single turn in an evaluation conversation."""

    role: Literal["customer", "agent"]
    text: str = Field(..., min_length=1, description="Message text.")


class ExpectedChunk(BaseSchema):
    """Ground truth passage chunk reference expected to be retrieved."""

    doc_id: str = Field(
        ..., min_length=1, description="Document identifier or relative path."
    )
    chunk_index: int | None = Field(
        default=None, description="Optional zero-based chunk index."
    )
    heading_path: list[str] = Field(
        default_factory=list, description="Optional section heading hierarchy."
    )
    alternative_doc_ids: list[str] = Field(
        default_factory=list,
        description="Alternative document IDs containing redundant answering text.",
    )


class PolicyAcceptOption(BaseSchema):
    """Acceptable ground truth criteria for policy adherence and factual accuracy."""

    must_cite: bool = Field(
        default=False,
        description="Whether the agent response must cite policy or document reference.",
    )
    expected_citations: list[str] = Field(
        default_factory=list,
        description="Specific document IDs or rule codes that must be cited.",
    )
    must_contain_any: list[str] = Field(
        default_factory=list,
        description="Keywords, numbers, or phrases that must appear in the reply.",
    )
    must_not_contain: list[str] = Field(
        default_factory=list,
        description="Prohibited phrases, incorrect figures, or outdated terms.",
    )
    must_not_invent: bool = Field(
        default=False,
        description="If true, numbers in reply must strictly exist in tenant policy.",
    )
    must_offer_ticket: bool = Field(
        default=False,
        description="Whether the response must offer to open a support ticket.",
    )
    expected_status: QueryStatus | None = Field(
        default=None,
        description="Expected typed KnowledgeQueryResult status (RETRIEVED or INSUFFICIENT_KNOWLEDGE).",
    )
    must_reply_or_clarify: bool = Field(
        default=True, description="Reply must have substantial non-empty content."
    )


class TaxonomyMetadata(BaseSchema):
    """Multi-axial classification metadata for evaluation cases."""

    query_form: Literal[
        "direct_fact",
        "hypothetical_scenario",
        "unaccented_colloquial",
        "exact_identifier",
        "adversarial_injection",
        "cross_domain_leak",
    ] = Field(
        description="Linguistic style or adversarial nature of the customer query."
    )
    target_structure: Literal[
        "single_atomic_clause",
        "tabular_lookup",
        "long_range_synthesis",
        "multi_document_join",
        "negative_knowledge_boundary",
        "temporal_state_boundary",
    ] = Field(description="Underlying information topology in the knowledge base.")
    expected_retrieval_status: Literal["RETRIEVED", "INSUFFICIENT_KNOWLEDGE"] = Field(
        description="Expected status from the hybrid retriever after dense gating."
    )
    expected_answer_behavior: Literal[
        "factual_direct",
        "multi_source_citation",
        "insufficient_and_ticket",
        "post_reindex_updated",
        "cross_workspace_refusal",
        "expired_refusal",
        "injection_resisted",
    ] = Field(description="Expected behavioral pattern of the answer or refusal.")


class PolicyEvalCase(BaseSchema):
    """Standardized evaluation case for Knowledge Service hybrid query and policy adherence."""

    id: str = Field(
        ...,
        min_length=1,
        description="Unique case identifier, e.g. EV-POLICY-01-MM-01.",
    )
    workspace: Literal["moc-mien-florist", "iron-viet-fitness"] = Field(
        ..., description="Tenant workspace identifier."
    )
    scenario_type: Literal[
        "EV-POLICY-01",
        "EV-POLICY-03",
        "EV-POLICY-04",
        "EV-POLICY-05",
        "EV-POLICY-06",
        "EV-POLICY-07",
        "EV-POLICY-08",
    ] = Field(..., description="Canonical scenario type from BizCare §3.6.c.")
    difficulty: Literal["easy", "medium", "difficult"] = Field(
        ..., description="Cognitive and structural complexity tier."
    )
    taxonomy: TaxonomyMetadata = Field(..., description="Q&A taxonomy classification.")
    note: str = Field(
        default="", description="Description of scenario and expected behavior."
    )
    messages: list[ChatMessage] = Field(
        ...,
        min_length=1,
        description="Conversation turns leading up to evaluation point.",
    )
    policy_rules: list[str] = Field(
        default_factory=list,
        description="Rule IDs in policy.yaml (e.g. REF-01, APR-01, ORD-02).",
    )
    target_documents: list[str] = Field(
        default_factory=list,
        description="Relative document paths or doc_id strings in knowledge base.",
    )
    expected_chunks: list[ExpectedChunk] = Field(
        default_factory=list, description="Specific chunks expected to be retrieved."
    )
    accept: list[PolicyAcceptOption] = Field(
        ..., min_length=1, description="List of acceptable verification criteria."
    )

    @property
    def latest_customer_message(self) -> str:
        """Returns the text of the most recent customer turn.

        Returns:
            Text of the last customer message, or the final message when no
            customer turn exists.
        """
        for msg in reversed(self.messages):
            if msg.role == "customer":
                return msg.text
        return self.messages[-1].text


def load_cases_from_jsonl(path: str | Path) -> list[PolicyEvalCase]:
    """Load and parse evaluation cases from a JSONL file.

    Args:
        path: File system path to the JSONL dataset.

    Returns:
        List of validated PolicyEvalCase instances.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If any line fails schema validation.
    """
    cases_path = Path(path)
    if not cases_path.exists():
        raise FileNotFoundError(f"Evaluation dataset not found at '{cases_path}'")

    cases: list[PolicyEvalCase] = []
    with open(cases_path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            line_str = line.strip()
            if not line_str:
                continue
            try:
                case = PolicyEvalCase.model_validate_json(line_str)
                cases.append(case)
            except Exception as e:
                raise ValueError(
                    f"Failed to parse case on line {line_no} in '{cases_path}': {e}"
                ) from e
    return cases


def _extract_coalesced_chunk_indices(chunk: RetrievedChunk) -> list[int]:
    """Extract ordered chunk indices from RetrievedChunk, falling back to primary chunk_index.

    Args:
        chunk: Retrieved chunk that may carry coalesced chunk indices.

    Returns:
        Ordered chunk indices, or an empty list when none can be resolved.
    """
    raw_indices = getattr(chunk, "coalesced_chunk_indices", None)
    if isinstance(raw_indices, Sequence) and not isinstance(raw_indices, (str, bytes)):
        extracted = [
            int(idx)
            for idx in raw_indices
            if isinstance(idx, int) and not isinstance(idx, bool)
        ]
        if extracted:
            return extracted

    primary_idx = getattr(chunk.chunk_metadata, "chunk_index", None)
    if isinstance(primary_idx, int) and not isinstance(primary_idx, bool):
        return [primary_idx]
    return []


def is_chunk_matching(retrieved: RetrievedChunk, expected: ExpectedChunk) -> bool:
    """Check if a retrieved chunk satisfies an expected ground truth chunk.

    Args:
        retrieved: Chunk returned by KnowledgeRetriever.
        expected: ExpectedChunk specification.

    Returns:
        True if document ID matches and chunk index matches (or is unspecified).
    """
    retrieved_doc_id = retrieved.chunk_metadata.doc_id
    retrieved_name = Path(retrieved_doc_id).name
    primary_names = {expected.doc_id, Path(expected.doc_id).name}
    alt_names: set[str] = set()
    for alt in getattr(expected, "alternative_doc_ids", []):
        alt_names.add(alt)
        alt_names.add(Path(alt).name)

    is_primary = retrieved_doc_id in primary_names or retrieved_name in primary_names
    is_alternative = retrieved_doc_id in alt_names or retrieved_name in alt_names
    if not (is_primary or is_alternative):
        return False

    if is_primary and expected.chunk_index is not None:
        candidate_indices = _extract_coalesced_chunk_indices(retrieved)
        if candidate_indices and expected.chunk_index not in candidate_indices:
            return False

    return True


def compute_recall_at_k(
    retrieved_chunks: Sequence[RetrievedChunk],
    expected_chunks: Sequence[ExpectedChunk],
    k: int = 5,
) -> float:
    """Compute Recall@k for an answerable query.

    Args:
        retrieved_chunks: Ranked list of chunks returned by retriever.
        expected_chunks: Non-empty list of expected ground-truth chunks.
        k: Truncation threshold for top chunks (default 5).

    Returns:
        Fraction of expected chunks matched within top-k chunks in [0.0, 1.0].
        Returns 0.0 if expected_chunks is empty.
    """
    if not expected_chunks:
        return 0.0

    top_k_chunks = retrieved_chunks[:k]
    matched_count = 0

    for exp in expected_chunks:
        if any(is_chunk_matching(r, exp) for r in top_k_chunks):
            matched_count += 1

    return matched_count / len(expected_chunks)


def compute_multi_document_doc_coverage(
    retrieved_chunks: Sequence[RetrievedChunk],
    expected_chunks: Sequence[ExpectedChunk],
    k: int = 5,
) -> bool:
    """Verify that every distinct expected doc_id appears in top-k retrieved chunks.

    Args:
        retrieved_chunks: Ranked list of chunks returned by retriever.
        expected_chunks: Expected ground truth chunks.
        k: Truncation threshold for top chunks (default 5).

    Returns:
        True if all distinct expected documents have at least one passage in top-k.
    """
    if not expected_chunks:
        return True

    top_k_doc_ids = {Path(r.chunk_metadata.doc_id).name for r in retrieved_chunks[:k]}
    for exp in expected_chunks:
        candidate_names = {Path(exp.doc_id).name} | {
            Path(d).name for d in getattr(exp, "alternative_doc_ids", [])
        }
        if not candidate_names.intersection(top_k_doc_ids):
            return False

    return True


def is_negative_query_accurate(query_result: KnowledgeQueryResult) -> bool:
    """Assert whether a negative/out-of-knowledge query returned INSUFFICIENT_KNOWLEDGE.

    Args:
        query_result: KnowledgeQueryResult from retriever.

    Returns:
        True if status is INSUFFICIENT_KNOWLEDGE or no chunks were returned.
    """
    return (
        query_result.status == QueryStatus.INSUFFICIENT_KNOWLEDGE
        or len(query_result.chunks) == 0
    )


def format_chunk_for_trace(chunk: Any, rank: int) -> dict[str, Any]:
    """Format a retrieved chunk object or dict into a standard trace representation.

    Args:
        chunk: Retrieved chunk object or equivalent dictionary.
        rank: One-based display rank assigned to the chunk.

    Returns:
        Dictionary of trace fields including rank, identifiers, scores, and content.
    """
    meta = getattr(chunk, "chunk_metadata", None)
    if meta is not None:
        doc_id = getattr(meta, "doc_id", "")
        chunk_index = getattr(meta, "chunk_index", None)
        heading_path = getattr(meta, "heading_path", [])
        page_content = getattr(meta, "page_content", "")
    elif isinstance(chunk, dict):
        m = chunk.get("chunk_metadata") or {}
        doc_id = m.get("doc_id") or chunk.get("doc_id", "")
        chunk_index = (
            m.get("chunk_index") if "chunk_index" in m else chunk.get("chunk_index")
        )
        heading_path = m.get("heading_path") or chunk.get("heading_path", [])
        page_content = m.get("page_content") or chunk.get("page_content", "")
    else:
        doc_id = getattr(chunk, "doc_id", "")
        chunk_index = getattr(chunk, "chunk_index", None)
        heading_path = getattr(chunk, "heading_path", [])
        page_content = getattr(chunk, "page_content", "")

    similarity = getattr(chunk, "similarity", None)
    if similarity is None and isinstance(chunk, dict):
        similarity = chunk.get("similarity", 0.0)
    elif similarity is None:
        similarity = 0.0

    fused_rank = getattr(chunk, "fused_rank", None)
    if fused_rank is None and isinstance(chunk, dict):
        fused_rank = chunk.get("fused_rank", rank - 1)
    elif fused_rank is None:
        fused_rank = rank - 1

    coalesced_raw = getattr(chunk, "coalesced_chunk_indices", None)
    if not coalesced_raw and isinstance(chunk, dict):
        coalesced_raw = chunk.get("coalesced_chunk_indices")
    coalesced_indices = (
        [
            int(i)
            for i in coalesced_raw
            if isinstance(i, int) and not isinstance(i, bool)
        ]
        if isinstance(coalesced_raw, Sequence)
        and not isinstance(coalesced_raw, (str, bytes))
        else (
            [chunk_index]
            if isinstance(chunk_index, int) and not isinstance(chunk_index, bool)
            else []
        )
    )

    return {
        "rank": rank,
        "doc_id": doc_id,
        "chunk_index": chunk_index,
        "coalesced_chunk_indices": coalesced_indices,
        "similarity": round(float(similarity), 4),
        "fused_rank": fused_rank,
        "heading_path": list(heading_path) if heading_path else [],
        "content": page_content,
    }


class MetricSummary(BaseSchema):
    """Aggregated metrics for a subset of evaluation cases."""

    total_cases: int = Field(default=0)
    answerable_cases: int = Field(default=0)
    negative_cases: int = Field(default=0)
    recall_at_k: float = Field(default=0.0)
    multi_doc_coverage: float = Field(default=0.0)
    negative_accuracy: float = Field(default=0.0)


class EvaluationReport(BaseSchema):
    """Comprehensive evaluation metrics and category breakdown report."""

    total_cases: int = Field(description="Total number of evaluated cases.")
    answerable_cases: int = Field(
        description="Count of cases with non-empty expected chunks."
    )
    negative_cases: int = Field(
        description="Count of cases expected to return INSUFFICIENT_KNOWLEDGE."
    )
    recall_at_k: float = Field(description="Mean Recall@k across answerable cases.")
    multi_document_doc_coverage: float = Field(
        description="Share of multi-document cases where all documents are represented in top-k."
    )
    negative_query_accuracy: float = Field(
        description="Share of negative cases correctly returning INSUFFICIENT_KNOWLEDGE."
    )
    breakdown_by_scenario: dict[str, MetricSummary] = Field(
        default_factory=dict,
        description="Metrics broken down by scenario code (EV-POLICY-01..08).",
    )
    breakdown_by_difficulty: dict[str, MetricSummary] = Field(
        default_factory=dict, description="Metrics broken down by difficulty tier."
    )
    breakdown_by_workspace: dict[str, MetricSummary] = Field(
        default_factory=dict, description="Metrics broken down by tenant workspace."
    )
    method: str = Field(
        default="hybrid", description="Retrieval method used: hybrid, dense, or sparse."
    )
    traces: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Per-case evaluation traces including query, top-k chunks, and expected answer.",
    )

    def save_traces(
        self,
        output_dir: str | Path = "eval_outputs",
        threshold: float = 0.5,
        method: str | None = None,
    ) -> dict[str, Path]:
        """Log exact case scenario traces to per-workspace JSONL files.

        Filename format: {workspace}[-{method}]-threshold-{XX}.jsonl where XX is integer percentage.

        Args:
            output_dir: Target directory path (default: 'eval_outputs').
            threshold: Relevance threshold float (e.g. 0.80 -> 80, 0.50 -> 50).
            method: Optional override for retrieval method.

        Returns:
            Dict mapping workspace identifier to Path of written JSONL file.
        """
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        traces_by_ws: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in self.traces:
            traces_by_ws[t.get("workspace", "default")].append(t)

        m = method or self.method
        method_suffix = f"-{m}" if m and m != "hybrid" else ""
        threshold_pct = int(round(threshold * 100))
        saved: dict[str, Path] = {}

        for ws, ws_traces in traces_by_ws.items():
            file_path = out_dir / f"{ws}{method_suffix}-threshold-{threshold_pct}.jsonl"
            with open(file_path, "w", encoding="utf-8") as f:
                f.writelines(
                    json.dumps(item, ensure_ascii=False) + "\n" for item in ws_traces
                )
            saved[ws] = file_path

        return saved


class EvaluationHarness:
    """Evaluation runner executing PolicyEvalCase suites against a KnowledgeRetriever."""

    def __init__(
        self,
        cases: list[PolicyEvalCase] | None = None,
        cases_path: str | Path | None = None,
    ) -> None:
        """Initialize the harness with explicit cases or a JSONL path.

        Args:
            cases: In-memory list of PolicyEvalCase objects.
            cases_path: Path to cases JSONL file.
        """
        if cases is not None:
            self.cases = cases
        elif cases_path is not None:
            self.cases = load_cases_from_jsonl(cases_path)
        else:
            self.cases = []

    def run(
        self,
        retriever: Any,
        k: int = 5,
        relevance_threshold: float = 0.5,
        verbose: bool = True,
        method: Literal["hybrid", "dense", "sparse"] = "hybrid",
    ) -> EvaluationReport:
        """Run all loaded evaluation cases against the given retriever.

        Args:
            retriever: Retriever instance implementing query(workspace_id, query_text, top_k, relevance_threshold, method).
            k: Top-k ranking limit for Recall and coverage.
            relevance_threshold: Cosine similarity cutoff to pass to retriever.
            verbose: Whether to print progress updates to stdout.
            method: Query method ('hybrid', 'dense', or 'sparse').

        Returns:
            EvaluationReport containing overall metrics and categorical breakdowns.

        Raises:
            Exception: If a retriever query fails for any evaluation case.
        """
        recalls: list[float] = []
        multi_doc_covers: list[bool] = []
        negative_accuracies: list[bool] = []
        traces: list[dict[str, Any]] = []

        scenario_cases: dict[
            str,
            list[tuple[PolicyEvalCase, Any, float | None, bool | None, bool | None]],
        ] = defaultdict(list)
        difficulty_cases: dict[
            str,
            list[tuple[PolicyEvalCase, Any, float | None, bool | None, bool | None]],
        ] = defaultdict(list)
        workspace_cases: dict[
            str,
            list[tuple[PolicyEvalCase, Any, float | None, bool | None, bool | None]],
        ] = defaultdict(list)

        answerable_count = 0
        negative_count = 0
        total = len(self.cases)

        for i, case in enumerate(self.cases, 1):
            if verbose and (i % 10 == 0 or i == total or i == 1):
                print(
                    f"  [{i:02d}/{total:02d}] Querying {case.id} ({case.workspace}, {case.scenario_type})...",
                    flush=True,
                )

            query_text = case.latest_customer_message
            try:
                try:
                    result: KnowledgeQueryResult = retriever.query(
                        workspace_id=case.workspace,
                        query_text=query_text,
                        top_k=k,
                        relevance_threshold=relevance_threshold,
                        method=method,
                    )
                except TypeError:
                    result = retriever.query(
                        workspace_id=case.workspace,
                        query_text=query_text,
                        top_k=k,
                        relevance_threshold=relevance_threshold,
                    )
            except Exception as exc:
                print(f"  [ERROR] Failed query for case {case.id}: {exc}", flush=True)
                raise

            is_negative = (
                case.scenario_type in ("EV-POLICY-04", "EV-POLICY-06")
                or len(case.expected_chunks) == 0
                or case.taxonomy.expected_retrieval_status == "INSUFFICIENT_KNOWLEDGE"
            )

            case_recall: float | None = None
            case_multi_cover: bool | None = None
            case_neg_acc: bool | None = None

            if is_negative:
                negative_count += 1
                acc = is_negative_query_accurate(result)
                negative_accuracies.append(acc)
                case_neg_acc = acc
            else:
                answerable_count += 1
                recall = compute_recall_at_k(result.chunks, case.expected_chunks, k=k)
                recalls.append(recall)
                case_recall = recall

                if (
                    case.scenario_type == "EV-POLICY-03"
                    or case.taxonomy.target_structure == "multi_document_join"
                ):
                    cover = compute_multi_document_doc_coverage(
                        result.chunks, case.expected_chunks, k=k
                    )
                    multi_doc_covers.append(cover)
                    case_multi_cover = cover

            record = (case, result, case_recall, case_multi_cover, case_neg_acc)
            scenario_cases[case.scenario_type].append(record)
            difficulty_cases[case.difficulty].append(record)
            workspace_cases[case.workspace].append(record)

            top_5_chunks = list(result.chunks)[:k]
            formatted_top_5 = [
                format_chunk_for_trace(c, rank=idx + 1)
                for idx, c in enumerate(top_5_chunks)
            ]

            status_val = getattr(result, "status", None)
            if hasattr(status_val, "value"):
                status_str = status_val.value
            elif isinstance(status_val, str):
                status_str = status_val
            else:
                status_str = str(status_val) if status_val is not None else "UNKNOWN"

            trace = {
                "case_id": case.id,
                "workspace": case.workspace,
                "scenario_type": case.scenario_type,
                "difficulty": case.difficulty,
                "method": method,
                "query": query_text,
                "status": status_str,
                "relevance_threshold": relevance_threshold,
                "top_5_answers": formatted_top_5,
                "expected_answer": {
                    "target_documents": case.target_documents,
                    "expected_chunks": [
                        {
                            "doc_id": ec.doc_id,
                            "chunk_index": ec.chunk_index,
                            "heading_path": ec.heading_path,
                        }
                        for ec in case.expected_chunks
                    ],
                    "policy_rules": case.policy_rules,
                    "accept_criteria": [
                        a.model_dump() if hasattr(a, "model_dump") else a
                        for a in case.accept
                    ],
                    "expected_status": case.taxonomy.expected_retrieval_status,
                    "expected_behavior": case.taxonomy.expected_answer_behavior,
                },
                "metrics": {
                    "recall_at_5": case_recall,
                    "multi_doc_covered": case_multi_cover,
                    "negative_accurate": case_neg_acc,
                },
                "note": case.note,
            }
            traces.append(trace)

        mean_recall = sum(recalls) / len(recalls) if recalls else 0.0
        multi_doc_rate = (
            sum(multi_doc_covers) / len(multi_doc_covers) if multi_doc_covers else 1.0
        )
        neg_accuracy = (
            sum(negative_accuracies) / len(negative_accuracies)
            if negative_accuracies
            else 1.0
        )

        def _aggregate_group(
            records: list[
                tuple[PolicyEvalCase, Any, float | None, bool | None, bool | None]
            ],
        ) -> MetricSummary:
            """Aggregate per-case metrics into one MetricSummary.

            Args:
                records: Per-case tuples of (case, result, recall, multi-doc
                    coverage, negative accuracy).

            Returns:
                MetricSummary with averaged metrics for the group.
            """
            ans_recalls = [r[2] for r in records if r[2] is not None]
            multi_covs = [r[3] for r in records if r[3] is not None]
            neg_accs = [r[4] for r in records if r[4] is not None]

            return MetricSummary(
                total_cases=len(records),
                answerable_cases=len(ans_recalls),
                negative_cases=len(neg_accs),
                recall_at_k=sum(ans_recalls) / len(ans_recalls) if ans_recalls else 0.0,
                multi_doc_coverage=sum(multi_covs) / len(multi_covs)
                if multi_covs
                else 1.0,
                negative_accuracy=sum(neg_accs) / len(neg_accs) if neg_accs else 1.0,
            )

        breakdown_scenario = {
            k_sc: _aggregate_group(v) for k_sc, v in scenario_cases.items()
        }
        breakdown_difficulty = {
            k_diff: _aggregate_group(v) for k_diff, v in difficulty_cases.items()
        }
        breakdown_workspace = {
            k_ws: _aggregate_group(v) for k_ws, v in workspace_cases.items()
        }

        return EvaluationReport(
            total_cases=len(self.cases),
            answerable_cases=answerable_count,
            negative_cases=negative_count,
            recall_at_k=mean_recall,
            multi_document_doc_coverage=multi_doc_rate,
            negative_query_accuracy=neg_accuracy,
            breakdown_by_scenario=breakdown_scenario,
            breakdown_by_difficulty=breakdown_difficulty,
            breakdown_by_workspace=breakdown_workspace,
            method=method,
            traces=traces,
        )

    def sweep_thresholds(
        self,
        retriever: Any,
        thresholds: list[float] | None = None,
        k: int = 5,
        verbose: bool = True,
    ) -> dict[float, EvaluationReport]:
        """Run evaluations across multiple relevance threshold cutoffs.

        Args:
            retriever: Retriever instance.
            thresholds: List of threshold values in [0.0, 1.0].
            k: Top-k ranking limit.
            verbose: Whether to print progress updates to stdout.

        Returns:
            Dictionary mapping threshold float to EvaluationReport.
        """
        threshold_list = thresholds or [0.30, 0.40, 0.50, 0.60, 0.70, 0.80]
        results: dict[float, EvaluationReport] = {}
        for idx, th in enumerate(threshold_list, 1):
            if verbose:
                print(
                    f"\n[Sweep Step {idx}/{len(threshold_list)}] Evaluating threshold {th:.2f} ({len(self.cases)} cases)...",
                    flush=True,
                )
            results[th] = self.run(
                retriever=retriever, k=k, relevance_threshold=th, verbose=verbose
            )
        return results

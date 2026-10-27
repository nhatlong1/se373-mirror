from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class PredictedSpan:
    """Represents a detected PII entity span."""

    start: int  # character offset in document text
    end: int
    label: str  # e.g. "private_person", "private_email"
    score: float


def strip_span_whitespace(text: str, spans: list[PredictedSpan]) -> list[PredictedSpan]:
    """Trim leading and trailing whitespace from predicted span boundaries."""
    out: list[PredictedSpan] = []
    for s in spans:
        new_start, new_end = s.start, s.end
        while new_start < new_end and text[new_start] in (" ", "\t", "\n", "\r"):
            new_start += 1
        while new_end > new_start and text[new_end - 1] in (" ", "\t", "\n", "\r"):
            new_end -= 1
        if new_start < new_end:
            out.append(PredictedSpan(new_start, new_end, s.label, s.score))
    return out


class ViterbiDecoder:
    """Constrained BIOES Viterbi decoder using NumPy."""

    def __init__(self, labels: list[str], b_bias: float = 0.0, e_bias: float = 0.0):
        self.labels = labels
        self.num_labels = len(labels)
        self.label2id = {label: idx for idx, label in enumerate(labels)}
        self.id2label = {idx: label for idx, label in enumerate(labels)}
        self.pii_types = [label[2:] for label in labels if label.startswith("S-")]
        self.b_bias = float(b_bias)
        self.e_bias = float(e_bias)
        self.trans = self._build_transition_scores()

    def _build_transition_scores(self) -> np.ndarray:
        n, l2i = self.num_labels, self.label2id
        mask = np.zeros((n, n), dtype=bool)
        end_states = {l2i["O"]}
        begin_states = {l2i["O"]}
        for pii_type in self.pii_types:
            b, i = l2i[f"B-{pii_type}"], l2i[f"I-{pii_type}"]
            e, s = l2i[f"E-{pii_type}"], l2i[f"S-{pii_type}"]
            end_states |= {e, s}
            begin_states |= {b, s}
            mask[b, i] = mask[b, e] = True
            mask[i, i] = mask[i, e] = True
        for from_state in end_states:
            for to_state in begin_states:
                mask[from_state, to_state] = True

        scores = np.full((n, n), -np.inf, dtype=np.float32)
        scores[mask] = 0.0
        for pii_type in self.pii_types:
            b, e = l2i[f"B-{pii_type}"], l2i[f"E-{pii_type}"]
            for from_s in range(n):
                if scores[from_s, b] > -np.inf:
                    scores[from_s, b] += self.b_bias
            for to_s in range(n):
                if scores[e, to_s] > -np.inf:
                    scores[e, to_s] += self.e_bias
        return scores

    def decode(
        self,
        logits: np.ndarray,
        offset_mapping: list[tuple[int, int]],
        text: str | None = None,
    ) -> list[PredictedSpan]:
        T, C = logits.shape
        assert C == self.num_labels, f"Expected {self.num_labels} labels, got {C}"

        viterbi_scores = np.full((T, C), -np.inf, dtype=np.float32)
        backpointers = np.zeros((T, C), dtype=np.int64)

        # t = 0: only O / B-* / S-* are valid start states
        start_mask = np.full(C, -np.inf, dtype=np.float32)
        for label, idx in self.label2id.items():
            if label == "O" or label.startswith("B-") or label.startswith("S-"):
                start_mask[idx] = 0.0
        viterbi_scores[0] = logits[0] + start_mask

        for t in range(1, T):
            scores_t = viterbi_scores[t - 1, :, None] + self.trans
            best_prev = np.max(scores_t, axis=0)
            best_idx = np.argmax(scores_t, axis=0)
            viterbi_scores[t] = logits[t] + best_prev
            backpointers[t] = best_idx

        # End constraint: only O / E-* / S-* valid at sequence end
        end_mask = np.full(C, -np.inf, dtype=np.float32)
        for label, idx in self.label2id.items():
            if label == "O" or label.startswith("E-") or label.startswith("S-"):
                end_mask[idx] = 0.0
        best_last = int(np.argmax(viterbi_scores[T - 1] + end_mask))

        path = [best_last]
        for t in range(T - 1, 0, -1):
            path.append(int(backpointers[t, path[-1]]))
        path.reverse()

        spans = self._path_to_spans(path, logits, offset_mapping)
        if text is not None:
            spans = strip_span_whitespace(text, spans)
        return spans

    def _path_to_spans(
        self,
        path: list[int],
        logits: np.ndarray,
        offset_mapping: list[tuple[int, int]],
    ) -> list[PredictedSpan]:
        spans: list[PredictedSpan] = []
        T = len(path)
        t = 0
        while t < T:
            label = self.id2label[path[t]]
            char_start, char_end = offset_mapping[t]

            if label.startswith("S-"):
                pii_type = label[2:]
                score = float(1.0 / (1.0 + np.exp(-logits[t, path[t]])))
                if char_start < char_end:
                    spans.append(PredictedSpan(char_start, char_end, pii_type, score))
                t += 1
            elif label.startswith("B-"):
                pii_type = label[2:]
                span_start, span_end = char_start, char_end
                tok_scores = [float(logits[t, path[t]])]
                t += 1
                while t < T:
                    inner = self.id2label[path[t]]
                    if inner == f"I-{pii_type}":
                        _, span_end = offset_mapping[t]
                        tok_scores.append(float(logits[t, path[t]]))
                        t += 1
                    elif inner == f"E-{pii_type}":
                        _, span_end = offset_mapping[t]
                        tok_scores.append(float(logits[t, path[t]]))
                        t += 1
                        break
                    else:
                        break
                if span_start < span_end:
                    mean_score = float(np.mean(tok_scores))
                    score = float(1.0 / (1.0 + np.exp(-mean_score)))
                    spans.append(PredictedSpan(span_start, span_end, pii_type, score))
            else:
                t += 1
        return spans

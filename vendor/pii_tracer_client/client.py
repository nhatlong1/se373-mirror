from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from safetensors.numpy import load_file
from tokenizers import Tokenizer

from .decoder import PredictedSpan, ViterbiDecoder
from .postprocess import partial_redact_span, postprocess_spans

DEFAULT_ASSETS_DIR = Path(__file__).parent / "assets"


class PiiTracerClient:
    """Lightweight, PyTorch-free PII-Tracer client for llama-server."""

    def __init__(
        self,
        endpoint: str = "http://oracle-vps-arm-1:8980",
        model: str = "pii-tracer",
        assets_dir: str | Path | None = None,
        timeout: float = 30.0,
    ):
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.timeout = float(timeout)

        assets_path = Path(assets_dir) if assets_dir else DEFAULT_ASSETS_DIR
        if not assets_path.exists():
            raise FileNotFoundError(
                f"Assets directory not found at '{assets_path}'. "
                "Ensure heads.safetensors, pii_head_config.json, and tokenizer.json exist."
            )

        heads_file = assets_path / "heads.safetensors"
        config_file = assets_path / "pii_head_config.json"
        tokenizer_file = assets_path / "tokenizer.json"

        for file_path in (heads_file, config_file, tokenizer_file):
            if not file_path.exists():
                raise FileNotFoundError(f"Required asset missing: {file_path}")

        # Load assets
        self.heads = load_file(str(heads_file))
        self.config = json.loads(config_file.read_text(encoding="utf-8"))
        self.tokenizer = Tokenizer.from_file(str(tokenizer_file))

        self.w_cls = self.heads["token_cls_head.weight"]  # (37, 1024)
        self.b_cls = self.heads["token_cls_head.bias"]  # (37,)
        self.w_sen = self.heads["sensitivity_head.weight"]  # (1, 1024)
        self.b_sen = self.heads["sensitivity_head.bias"]  # (1,)

        self.decoder = ViterbiDecoder(
            self.config["labels"],
            self.config.get("viterbi_b_bias", 0.0),
            self.config.get("viterbi_e_bias", 0.0),
        )

    def predict(
        self,
        text: str,
        threshold: float | None = None,
        max_length: int = 4096,
        postprocess: bool = True,
        relabel_cccd_as: str = "cccd",
    ) -> tuple[list[PredictedSpan], float]:
        """Detect PII entity spans and compute document sensitivity.

        Args:
            text: Input text to analyze.
            threshold: Optional minimum confidence score (0.0 to 1.0) to retain a span.
            max_length: Maximum token length before truncation.

        Returns:
            spans: List of PredictedSpan objects with label, start, end, and confidence score.
            sensitivity: Document sensitivity score between 0.0 and 1.0.
        """
        if not text or not text.strip():
            return [], 0.0

        # Tokenize locally for offset mapping and truncation
        enc = self.tokenizer.encode(text)
        if len(enc.ids) == 0:
            return [], 0.0

        # Enforce max length truncation
        if len(enc.ids) > max_length:
            # Re-truncate
            offsets = enc.offsets[:max_length]
            char_limit = offsets[-1][1]
            text_to_send = text[:char_limit]
        else:
            offsets = enc.offsets
            text_to_send = text

        # Query llama-server embeddings endpoint
        url = f"{self.endpoint}/embeddings"
        payload = json.dumps({"content": text_to_send, "model": self.model}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
        )

        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as e:
            raise ConnectionError(f"Failed to communicate with llama-server at {url}: {e}") from e

        if not data or not isinstance(data, list) or "embedding" not in data[0]:
            raise ValueError(f"Unexpected response structure from {url}: {data}")

        emb = np.array(data[0]["embedding"], dtype=np.float32)
        if emb.shape[0] != len(offsets):
            # If server tokenization returned slightly different token count, clamp to min
            min_len = min(emb.shape[0], len(offsets))
            emb = emb[:min_len]
            offsets = offsets[:min_len]

        # Token classification logits: [T, 37]
        logits = emb @ self.w_cls.T + self.b_cls

        # Sensitivity logit: [1] -> sigmoid
        sen_logit = emb.mean(axis=0) @ self.w_sen.T + self.b_sen
        sensitivity = float(1.0 / (1.0 + np.exp(-sen_logit.item())))

        # Viterbi decoding
        spans = self.decoder.decode(logits, offsets, text=text)
        if postprocess:
            spans = postprocess_spans(text, spans, relabel_cccd_as=relabel_cccd_as)
        if threshold is not None:
            spans = [s for s in spans if s.score >= threshold]
        return spans, sensitivity

    def mask(
        self,
        text: str,
        placeholder: str = "[{label}]",
        partial: bool = False,
        phone_keep_last: int = 4,
        default_keep_first: int = 4,
        **kwargs: Any,
    ) -> str:
        """Return the input text with all detected PII spans masked or partially redacted."""
        spans, _ = self.predict(text, **kwargs)
        masked_text = text
        for s in sorted(spans, key=lambda s: -s.start):
            if partial:
                rep = partial_redact_span(
                    text[s.start : s.end],
                    s.label,
                    phone_keep_last=phone_keep_last,
                    default_keep_first=default_keep_first,
                )
            else:
                rep = placeholder.format(label=s.label.upper())
            masked_text = masked_text[: s.start] + rep + masked_text[s.end :]
        return masked_text

    def redact(
        self,
        text: str,
        phone_keep_last: int = 4,
        default_keep_first: int = 4,
        **kwargs: Any,
    ) -> str:
        """Return the input text with type-dependent partial redaction applied."""
        return self.mask(
            text,
            partial=True,
            phone_keep_last=phone_keep_last,
            default_keep_first=default_keep_first,
            **kwargs,
        )

"""Unit tests for configurable embedding task prompt formatting and startup validation."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from core.config import ModelProvider, Settings
from services.knowledge.embedder import KnowledgeEmbedder


def _build_test_settings(**kwargs) -> Settings:
    """Helper to build a valid Settings instance with overrides."""
    base = {
        "qdrant_url": "http://localhost:6333",
        "qdrant_api_key": "test_key",
        "fs_s3_endpoint": "http://localhost:8333",
        "seaweedfs_access_key": "min_twenty_chars_access_key_123",
        "seaweedfs_secret_key": "min_forty_chars_secret_key_12345678901234567890",
        "embedding_endpoint": "http://localhost:8980",
        "embedding_model": "test-embed-model",
        "model_id": "test-chat-model",
        "model_provider": ModelProvider.OPENAI,
        "openai_api_key": "test_openai_key",
        "openai_base_url": "http://localhost:8000/v1",
    }
    base.update(kwargs)
    return Settings(**base)


class TestSettingsTaskPromptingValidation:
    """Tests fail-fast startup interpolation validation in Settings."""

    def test_disabled_task_prompting_skips_validation(self):
        """When task prompting is disabled, malformed template strings do not raise."""
        settings = _build_test_settings(
            embedding_use_task_prompting=False,
            embedding_task_indexing_prompt="invalid without content",
            embedding_task_search_prompt="invalid without query",
        )
        assert settings.embedding_use_task_prompting is False

    def test_indexing_prompt_missing_content_placeholder_raises(self):
        """When enabled, indexing prompt without {content} raises ValueError."""
        with pytest.raises(ValidationError, match="must contain '{content}' placeholder"):
            _build_test_settings(
                embedding_use_task_prompting=True,
                embedding_task_indexing_prompt="title: {title} | missing content placeholder",
            )

    def test_indexing_prompt_unexpected_placeholder_raises(self):
        """When enabled, indexing prompt with unknown placeholder raises ValueError."""
        with pytest.raises(ValidationError, match="unexpected placeholder"):
            _build_test_settings(
                embedding_use_task_prompting=True,
                embedding_task_indexing_prompt="title: {title} | {content} | {unexpected}",
            )

    def test_indexing_prompt_valid_with_and_without_title(self):
        """Valid indexing prompt with {title} and {content} or only {content} passes."""
        s1 = _build_test_settings(
            embedding_use_task_prompting=True,
            embedding_task_indexing_prompt="title: {title} | text: {content}",
        )
        assert s1.embedding_task_indexing_prompt == "title: {title} | text: {content}"

        s2 = _build_test_settings(
            embedding_use_task_prompting=True,
            embedding_task_indexing_prompt="passage: {content}",
        )
        assert s2.embedding_task_indexing_prompt == "passage: {content}"

    @pytest.mark.parametrize(
        "field_name",
        [
            "embedding_task_search_prompt",
            "embedding_task_qa_prompt",
            "embedding_task_factchecking_prompt",
            "embedding_task_classification_prompt",
            "embedding_task_clustering_prompt",
            "embedding_task_similarity_prompt",
        ],
    )
    def test_query_prompt_missing_query_placeholder_raises(self, field_name):
        """When enabled, any query prompt missing {query} raises ValueError."""
        override = {
            "embedding_use_task_prompting": True,
            field_name: "task: some task without placeholder",
        }
        with pytest.raises(ValidationError, match="must contain '{query}' placeholder"):
            _build_test_settings(**override)

    def test_query_prompt_unexpected_placeholder_raises(self):
        """When enabled, query prompt with unknown placeholder raises ValueError."""
        with pytest.raises(ValidationError, match="unexpected placeholder"):
            _build_test_settings(
                embedding_use_task_prompting=True,
                embedding_task_search_prompt="task: search | query: {query} | extra: {extra}",
            )

    def test_all_valid_task_prompts_pass(self):
        """All valid task instruction prompts load without error."""
        settings = _build_test_settings(
            embedding_use_task_prompting=True,
            embedding_task_indexing_prompt="title: {title} | text: {content}",
            embedding_task_search_prompt="task: search result | query: {query}",
            embedding_task_qa_prompt="task: question answering | query: {query}",
            embedding_task_factchecking_prompt="task: fact checking | query: {query}",
            embedding_task_classification_prompt="task: classification | query: {query}",
            embedding_task_clustering_prompt="task: clustering | query: {query}",
            embedding_task_similarity_prompt="task: sentence similarity | query: {query}",
        )
        assert settings.embedding_use_task_prompting is True

    def test_default_settings_loads_embeddinggemma_defaults(self):
        """Settings defaults embedding_use_task_prompting=True and populates EmbeddingGemma templates."""
        settings = _build_test_settings()
        assert settings.embedding_use_task_prompting is True
        assert settings.embedding_task_indexing_prompt == "title: {title} | text: {content}"
        assert settings.embedding_task_search_prompt == "task: search result | query: {query}"
        assert settings.embedding_task_qa_prompt == "task: question answering | query: {query}"
        assert settings.embedding_task_factchecking_prompt == "task: fact checking | query: {query}"
        assert settings.embedding_task_classification_prompt == "task: classification | query: {query}"
        assert settings.embedding_task_clustering_prompt == "task: clustering | query: {query}"
        assert settings.embedding_task_similarity_prompt == "task: sentence similarity | query: {query}"


class TestKnowledgeEmbedderTaskPrompting:
    """Tests runtime text formatting and embedding dispatch in KnowledgeEmbedder."""

    @pytest.fixture
    def mock_sparse(self):
        sparse = MagicMock()
        item = MagicMock()
        item.indices = [0, 1]
        item.values = [1.0, 1.0]
        sparse.embed.return_value = [item]
        sparse.query_embed.return_value = [item]
        return sparse

    def test_task_prompting_defaults_to_settings(self, mock_sparse):
        """When use_task_prompting is omitted (None), KnowledgeEmbedder defaults to Settings value."""
        embedder = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            sparse_model=mock_sparse,
        )
        assert embedder.use_task_prompting is True

    def test_task_prompting_disabled_passes_raw_texts(self, mock_sparse):
        """When use_task_prompting is False, indexing and query texts remain untouched."""
        embedder = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            use_task_prompting=False,
            indexing_prompt="title: {title} | text: {content}",
            sparse_model=mock_sparse,
        )

        assert embedder._format_indexing_texts(["sample content"], ["My Title"]) == ["sample content"]
        assert embedder._format_query_text("sample query", "search") == "sample query"

    def test_format_indexing_texts_batch_and_title_handling(self, mock_sparse):
        """When enabled, indexing texts format with titles, lowercase 'none' fallback,
        and handle shorter title lists.
        """
        embedder = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            use_task_prompting=True,
            indexing_prompt="title: {title} | text: {content}",
            sparse_model=mock_sparse,
        )

        texts = ["Text 1", "Text 2", "Text 3", "Text 4"]
        # 1 valid title, 1 None title, 1 falsy empty string title, and 4th missing entirely from shorter titles list
        titles = ["Chính sách giao hàng", None, ""]

        formatted = embedder._format_indexing_texts(texts, titles=titles)
        assert len(formatted) == len(texts)
        assert formatted[0] == "title: Chính sách giao hàng | text: Text 1"
        assert formatted[1] == "title: none | text: Text 2"
        assert formatted[2] == "title: none | text: Text 3"
        assert formatted[3] == "title: none | text: Text 4"

    def test_format_indexing_texts_shortcuts(self, mock_sparse):
        """Fast paths: template without {title} and omitted titles list."""
        embedder_no_title = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            use_task_prompting=True,
            indexing_prompt="passage: {content}",
            sparse_model=mock_sparse,
        )
        res1 = embedder_no_title._format_indexing_texts(["Chunk A", "Chunk B"], titles=["Doc 1", "Doc 2"])
        assert res1 == ["passage: Chunk A", "passage: Chunk B"]

        embedder_with_title = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            use_task_prompting=True,
            indexing_prompt="title: {title} | text: {content}",
            sparse_model=mock_sparse,
        )
        res2 = embedder_with_title._format_indexing_texts(["Chunk C", "Chunk D"], titles=None)
        assert res2 == ["title: none | text: Chunk C", "title: none | text: Chunk D"]

        res3 = embedder_with_title._format_indexing_texts(["Chunk E"], titles=[])
        assert res3 == ["title: none | text: Chunk E"]

    def test_format_query_text_by_task_type(self, mock_sparse):
        """When enabled, query text is prepended with the appropriate task template."""
        embedder = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            use_task_prompting=True,
            task_prompts={
                "search": "task: search result | query: {query}",
                "qa": "task: question answering | query: {query}",
                "factchecking": "task: fact checking | query: {query}",
            },
            sparse_model=mock_sparse,
        )

        assert (
            embedder._format_query_text("Giao hàng trễ", task="search") == "task: search result | query: Giao hàng trễ"
        )
        assert (
            embedder._format_query_text("Giao hàng trễ", task="qa") == "task: question answering | query: Giao hàng trễ"
        )
        assert (
            embedder._format_query_text("Giao hàng trễ", task="factchecking")
            == "task: fact checking | query: Giao hàng trễ"
        )
        # Unconfigured task falls back to raw query
        with pytest.raises(ValueError, match="No prompt template defined for task 'unknown_task'"):
            embedder._format_query_text("Giao hàng trễ", task="unknown_task")

    def test_embed_texts_applies_prompt_to_dense_only(self, mock_sparse):
        """Dense embed_texts applies template; sparse embed_sparse_texts remains raw."""
        embedder = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            use_task_prompting=True,
            indexing_prompt="title: {title} | text: {content}",
            sparse_model=mock_sparse,
        )

        mock_client = MagicMock()
        mock_client.embeddings.create.return_value = SimpleNamespace(
            data=[
                SimpleNamespace(index=0, embedding=[0.1] * 768),
                SimpleNamespace(index=1, embedding=[0.2] * 768),
            ],
            usage=SimpleNamespace(prompt_tokens=12, total_tokens=12),
        )
        embedder._client = mock_client

        raw_texts = ["Chunk 1 body", "Chunk 2 body"]
        titles = ["Doc A", "Doc B"]

        # Dense embedding call
        vectors = embedder.embed_texts(raw_texts, titles=titles)
        assert len(vectors) == 2

        # Verify that mock_client.embeddings.create received formatted texts
        called_batch = mock_client.embeddings.create.call_args.kwargs["input"]
        assert called_batch == [
            "title: Doc A | text: Chunk 1 body",
            "title: Doc B | text: Chunk 2 body",
        ]

        # Sparse embedding call must NOT receive task prompt templates
        sparse_vecs = embedder.embed_sparse_texts(raw_texts)
        assert len(sparse_vecs) == 1
        called_sparse_input = mock_sparse.embed.call_args[0][0]
        assert all("title:" not in t for t in called_sparse_input)

    def test_embed_query_applies_prompt_to_dense_only(self, mock_sparse):
        """Dense embed_query applies task template; sparse embed_sparse_query remains raw."""
        embedder = KnowledgeEmbedder(
            endpoint_url="http://mock-host:8980",
            model_name="mock-model",
            use_task_prompting=True,
            task_prompts={"search": "task: search result | query: {query}"},
            sparse_model=mock_sparse,
        )

        mock_client = MagicMock()
        mock_client.embeddings.create.return_value = SimpleNamespace(
            data=[SimpleNamespace(index=0, embedding=[0.1] * 768)],
            usage=SimpleNamespace(prompt_tokens=8, total_tokens=8),
        )
        embedder._client = mock_client

        query = "Phí ship quận 7 là bao nhiêu?"
        vec = embedder.embed_query(query, task="search")
        assert len(vec) == 768

        # Dense client received formatted query
        mock_client.embeddings.create.assert_called_once_with(
            model="mock-model",
            input=["task: search result | query: Phí ship quận 7 là bao nhiêu?"],
        )

        # Sparse client received raw query
        embedder.embed_sparse_query(query)
        mock_sparse.query_embed.assert_called_once()
        called_query = mock_sparse.query_embed.call_args[0][0]
        assert "task: search result" not in called_query

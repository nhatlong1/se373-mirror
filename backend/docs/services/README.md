# Domain services architecture

The domain services subsystem implements the core business logic, document processing pipelines, and multi-tenant persistence layers of the BizCare backend. It is located under [src/services/](../../src/services/).

## Subsystem purpose

The domain service layer encapsulates business domain operations, data pipelines, and persistence mechanisms away from HTTP presentation controllers and agent graph nodes.

## Documentation index

- [Knowledge base](knowledge/README.md): Multi-tenant document ingestion, format normalization, structural chunking, dual dense and sparse vector indexing, SeaweedFS S3 object store versioning, and semantic retrieval.

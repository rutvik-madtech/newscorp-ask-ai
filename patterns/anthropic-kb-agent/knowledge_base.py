"""Amazon Bedrock Knowledge Base retrieval, returned as Claude search_result blocks."""

from __future__ import annotations

import logging
import posixpath
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlparse

import boto3
from botocore.config import Config

logger = logging.getLogger(__name__)

# A single chunk is rarely this long; the cap keeps one odd document from
# flooding the context window.
MAX_CHUNK_CHARS = 12000
MAX_QUERY_CHARS = 1000

_LOCATION_FIELDS = (
    ("s3Location", "uri"),
    ("webLocation", "url"),
    ("confluenceLocation", "url"),
    ("sharePointLocation", "url"),
    ("salesforceLocation", "url"),
    ("googleDriveLocation", "url"),
    ("oneDriveLocation", "url"),
    ("kendraDocumentLocation", "uri"),
    ("customDocumentLocation", "id"),
    ("sqlLocation", "query"),
)
_TITLE_KEYS = ("title", "Title", "document_title", "x-amz-bedrock-kb-title", "name")
_URI_METADATA_KEY = "x-amz-bedrock-kb-source-uri"


@dataclass
class KbChunk:
    text: str
    uri: str
    title: str
    score: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_search_result(self) -> dict[str, Any]:
        """A search_result content block, so Claude can cite this chunk."""
        return {
            "type": "search_result",
            "source": self.uri,
            "title": self.title,
            "content": [{"type": "text", "text": self.text}],
            "citations": {"enabled": True},
        }


def _location_uri(location: dict[str, Any]) -> str:
    for key, attr in _LOCATION_FIELDS:
        value = (location.get(key) or {}).get(attr)
        if value:
            return str(value)
    return ""


def _title_from_uri(uri: str) -> str:
    if not uri:
        return ""
    parsed = urlparse(uri)
    name = posixpath.basename(parsed.path.rstrip("/")) if parsed.path else ""
    if name:
        return unquote(name)
    return parsed.netloc or uri


def _content_text(content: dict[str, Any]) -> str:
    if content.get("text"):
        return str(content["text"])
    rows = content.get("row")
    if rows:
        return "\n".join(
            f"{col.get('columnName', '')}: {col.get('columnValue', '')}" for col in rows
        )
    for media in ("audio", "video"):
        segment = content.get(media) or {}
        text = segment.get("transcription") or segment.get("summary")
        if text:
            return str(text)
    return ""


def parse_retrieval_result(result: dict[str, Any], index: int) -> KbChunk | None:
    text = _content_text(result.get("content") or {}).strip()
    if not text:
        return None
    metadata = result.get("metadata") or {}
    uri = _location_uri(result.get("location") or {}) or str(
        metadata.get(_URI_METADATA_KEY) or ""
    )
    if not uri:
        uri = f"kb-result-{index + 1}"
    title = ""
    for key in _TITLE_KEYS:
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            title = value.strip()
            break
    title = title or _title_from_uri(uri) or "Knowledge base document"
    if len(text) > MAX_CHUNK_CHARS:
        text = text[:MAX_CHUNK_CHARS] + " [truncated]"
    return KbChunk(
        text=text,
        uri=uri,
        title=title[:300],
        score=result.get("score"),
        metadata=metadata,
    )


class KnowledgeBase:
    """Thin wrapper over bedrock-agent-runtime Retrieve. Calls are blocking."""

    def __init__(
        self,
        kb_id: str,
        region: str,
        number_of_results: int,
        search_type: str = "",
        client: Any | None = None,
    ) -> None:
        self.kb_id = kb_id
        self.number_of_results = number_of_results
        self.search_type = search_type
        self._client = client or boto3.client(
            "bedrock-agent-runtime",
            region_name=region,
            config=Config(retries={"max_attempts": 4, "mode": "adaptive"}),
        )

    def retrieve(self, query: str) -> list[KbChunk]:
        vector_config: dict[str, Any] = {"numberOfResults": self.number_of_results}
        if self.search_type:
            vector_config["overrideSearchType"] = self.search_type
        response = self._client.retrieve(
            knowledgeBaseId=self.kb_id,
            retrievalQuery={"text": query[:MAX_QUERY_CHARS]},
            retrievalConfiguration={"vectorSearchConfiguration": vector_config},
        )
        chunks = []
        for index, result in enumerate(response.get("retrievalResults", [])):
            chunk = parse_retrieval_result(result, index)
            if chunk is not None:
                chunks.append(chunk)
        return chunks

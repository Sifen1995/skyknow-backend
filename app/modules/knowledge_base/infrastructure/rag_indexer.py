import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import set_tenant_search_path

EmbedderFn = Callable[[list[str]], Awaitable[list[list[float]]]]


@dataclass(frozen=True)
class MarkdownChunk:
    chunk_index: int
    heading: str | None
    content: str


def chunk_markdown(
    markdown: str,
    *,
    title: str | None = None,
    target_words: int = 450,
    overlap_words: int = 75,
) -> list[MarkdownChunk]:
    """Split Markdown by H1/H2/H3 headings, then chunk into ~500-700 token segments with ~100-token overlap."""
    sections: list[tuple[str | None, list[str]]] = []
    current_heading: str | None = title
    current_lines: list[str] = []

    for line in markdown.splitlines():
        match = re.match(r"^(#{1,3})\s+(.+?)\s*$", line)
        if match:
            if current_lines and any(ln.strip() for ln in current_lines):
                sections.append((current_heading, current_lines))
            current_heading = match.group(2).strip()
            current_lines = [line]
        else:
            current_lines.append(line)

    if current_lines and any(ln.strip() for ln in current_lines):
        sections.append((current_heading, current_lines))

    chunks: list[MarkdownChunk] = []
    step = max(1, target_words - overlap_words)

    for heading, lines in sections:
        section_text = "\n".join(lines).strip()
        if not section_text:
            continue
        words = section_text.split()
        if len(words) <= target_words:
            chunks.append(
                MarkdownChunk(
                    chunk_index=len(chunks),
                    heading=heading,
                    content=section_text,
                )
            )
            continue

        start = 0
        while start < len(words):
            end = min(len(words), start + target_words)
            segment = " ".join(words[start:end]).strip()
            if segment:
                chunks.append(
                    MarkdownChunk(
                        chunk_index=len(chunks),
                        heading=heading,
                        content=segment,
                    )
                )
            if end >= len(words):
                break
            start += step

    return chunks


async def index_article_version(
    db: AsyncSession,
    tenant_schema: str,
    article_id: UUID,
    article_version_id: UUID,
    *,
    embedder: EmbedderFn,
    commit: bool = True,
) -> int:
    """Chunk an article version, embed via injected embedder, and atomically replace article_chunks."""
    await set_tenant_search_path(db, tenant_schema)

    version_row = (
        await db.execute(
            text(
                """
                SELECT av.title, av.content,
                       (SELECT ij.filename FROM ingestion_jobs ij
                        WHERE ij.article_version_id = av.id
                        ORDER BY ij.created_at DESC LIMIT 1) AS source_filename
                FROM article_versions av
                WHERE av.id = :version_id AND av.article_id = :article_id
                """
            ),
            {"version_id": article_version_id, "article_id": article_id},
        )
    ).first()
    if version_row is None:
        raise RuntimeError(
            f"Article version '{article_version_id}' for article '{article_id}' was not found."
        )

    title = str(version_row[0])
    content = str(version_row[1])
    source_filename = str(version_row[2]) if version_row[2] is not None else None

    chunks = chunk_markdown(content, title=title)
    embeddings = await embedder([c.content for c in chunks])

    await db.execute(
        text("DELETE FROM article_chunks WHERE article_id = :article_id"),
        {"article_id": article_id},
    )

    for chunk, vec in zip(chunks, embeddings, strict=True):
        vec_literal = "[" + ",".join(f"{v:.8f}" for v in vec) + "]"
        meta = json.dumps(
            {
                "heading": chunk.heading,
                "source_filename": source_filename,
            }
        )
        await db.execute(
            text(
                """
                INSERT INTO article_chunks (
                    id, article_id, article_version_id, chunk_index, content, metadata, embedding
                )
                VALUES (
                    :id, :article_id, :version_id, :chunk_index, :content,
                    CAST(:metadata AS jsonb), CAST(:embedding AS vector)
                )
                """
            ),
            {
                "id": uuid4(),
                "article_id": article_id,
                "version_id": article_version_id,
                "chunk_index": chunk.chunk_index,
                "content": chunk.content,
                "metadata": meta,
                "embedding": vec_literal,
            },
        )

    if commit:
        await db.commit()
    return len(chunks)

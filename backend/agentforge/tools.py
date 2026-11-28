import json
import re
import logging
import xml.etree.ElementTree as ET
from uuid import uuid4
from urllib.parse import urlparse

import requests

from .database import get_connection

logger = logging.getLogger(__name__)


def store_document(user_id: str, name: str, content: str) -> str:
    from .aws_clients import documents_bucket, s3

    document_id = str(uuid4())
    s3.put_object(
        Bucket=documents_bucket,
        Key=f"documents/{user_id}/{document_id}.json",
        Body=json.dumps({"name": name, "content": content}, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json; charset=utf-8",
    )
    return document_id


def search_documents(query: str, limit: int = 5, user_id: str | None = None) -> str:
    """Retrieve the most keyword-relevant excerpts from uploaded text documents."""
    terms = {term.lower() for term in re.findall(r"[\w-]{3,}", query)}
    if user_id is None:
        with get_connection() as connection:
            documents = connection.execute("SELECT id, name, content FROM documents").fetchall()
    else:
        from .aws_clients import documents_bucket, s3

        documents = []
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=documents_bucket, Prefix=f"documents/{user_id}/"):
            for item in page.get("Contents", []):
                response = s3.get_object(Bucket=documents_bucket, Key=item["Key"])
                stored = json.loads(response["Body"].read().decode("utf-8"))
                documents.append({"name": stored["name"], "content": stored["content"]})

    ranked = []
    for document in documents:
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", document["content"]) if part.strip()]
        for index, paragraph in enumerate(paragraphs, start=1):
            words = {term.lower() for term in re.findall(r"[\w-]{3,}", paragraph)}
            score = len(terms & words)
            if score:
                ranked.append((score, document["name"], index, paragraph[:1400]))

    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked:
        return "No matching uploaded document excerpts were found. Do not infer document facts."
    return "\n\n".join(
        f"[Document: {name}; excerpt {index}]\n{text}"
        for _, name, index, text in ranked[:limit]
    )


def search_web(query: str, limit: int = 6) -> list[dict[str, str]]:
    """Search public news pages through Google's unauthenticated RSS search feed."""
    try:
        response = requests.get(
            "https://news.google.com/rss/search",
            params={"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"},
            headers={"User-Agent": "AgentForge/0.1"},
            timeout=15,
        )
        response.raise_for_status()
        root = ET.fromstring(response.content)
    except (requests.RequestException, ET.ParseError):
        logger.exception("Google News RSS search failed")
        return []
    results = []
    for item in root.findall("./channel/item")[:limit]:
        url = item.findtext("link", default="").strip()
        parsed_url = urlparse(url)
        if parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username or parsed_url.password:
            logger.warning("Skipping search result with an unsafe URL")
            continue
        description = item.findtext("description", default="")
        results.append({
            "title": item.findtext("title", default="Untitled result"),
            "url": url,
            "snippet": re.sub(r"<[^>]+>", " ", description).strip(),
        })
    return results

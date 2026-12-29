from __future__ import annotations

import asyncio
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import httpx

from thesis.core.storage import DomainError

_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}


@dataclass(frozen=True, slots=True)
class ArxivMetadata:
    arxiv_id: str
    title: str
    authors: list[str]
    year: int | None
    abstract: str | None
    doi: str | None


class ArxivClient:
    """Throttled arXiv metadata & PDF fetcher (strictly fixed arXiv URLs)."""

    _last_request_ts: float = 0.0

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        throttle_seconds: float = 3.0,
    ) -> None:
        self._transport = transport
        self._throttle_seconds = throttle_seconds

    async def _throttle(self) -> None:
        if self._throttle_seconds <= 0:
            return
        elapsed = time.monotonic() - ArxivClient._last_request_ts
        if elapsed < self._throttle_seconds:
            await asyncio.sleep(self._throttle_seconds - elapsed)
        ArxivClient._last_request_ts = time.monotonic()

    async def fetch_metadata(self, arxiv_id: str) -> ArxivMetadata:
        await self._throttle()
        url = f"https://export.arxiv.org/api/query?id_list={arxiv_id}"
        async with httpx.AsyncClient(
            timeout=20.0,
            transport=self._transport,
            follow_redirects=True,
            headers={"User-Agent": "thesis-academic-assistant/0.1"},
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                raise DomainError(
                    "ARXIV_API_ERROR",
                    f"arXiv API returned HTTP {resp.status_code}",
                    status_code=502,
                    retryable=resp.status_code >= 500 or resp.status_code == 429,
                )
            return self._parse_atom(arxiv_id, resp.text)

    async def download_pdf(self, arxiv_id: str, *, max_bytes: int) -> bytes:
        await self._throttle()
        url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
        async with httpx.AsyncClient(
            timeout=60.0,
            transport=self._transport,
            follow_redirects=True,
            headers={"User-Agent": "thesis-academic-assistant/0.1"},
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                raise DomainError(
                    "ARXIV_PDF_DOWNLOAD_FAILED",
                    f"arXiv PDF download returned HTTP {resp.status_code}",
                    status_code=502,
                    retryable=resp.status_code >= 500 or resp.status_code == 429,
                )
            content = resp.content
            if len(content) > max_bytes:
                raise DomainError(
                    "FILE_TOO_LARGE",
                    "Downloaded arXiv PDF exceeds max size limit",
                    status_code=413,
                    retryable=False,
                )
            if not content.startswith(b"%PDF-"):
                raise DomainError(
                    "ARXIV_PDF_INVALID",
                    "Downloaded arXiv payload is not a valid PDF",
                    status_code=502,
                    retryable=False,
                )
            return content

    @staticmethod
    def _parse_atom(arxiv_id: str, xml_text: str) -> ArxivMetadata:
        root = ET.fromstring(xml_text)
        entry = root.find("atom:entry", _ATOM_NS)
        if entry is None:
            raise DomainError(
                "ARXIV_NOT_FOUND",
                f"No arXiv entry found for {arxiv_id}",
                status_code=404,
                retryable=False,
            )
        title_el = entry.find("atom:title", _ATOM_NS)
        raw_title = (title_el.text or "").strip() if title_el is not None else ""
        title = " ".join(raw_title.split()) or f"arXiv:{arxiv_id}"

        authors: list[str] = []
        for author_el in entry.findall("atom:author", _ATOM_NS):
            name_el = author_el.find("atom:name", _ATOM_NS)
            if name_el is not None and name_el.text and name_el.text.strip():
                authors.append(" ".join(name_el.text.split()))

        pub_el = entry.find("atom:published", _ATOM_NS)
        year: int | None = None
        if pub_el is not None and pub_el.text and len(pub_el.text.strip()) >= 4:
            try:
                yr = int(pub_el.text.strip()[:4])
                if 1900 <= yr <= 2100:
                    year = yr
            except ValueError:
                year = None

        summary_el = entry.find("atom:summary", _ATOM_NS)
        abstract = (
            " ".join((summary_el.text or "").split())
            if summary_el is not None and summary_el.text
            else None
        )

        doi_el = entry.find("arxiv:doi", _ATOM_NS)
        doi = doi_el.text.strip() if doi_el is not None and doi_el.text else None

        return ArxivMetadata(
            arxiv_id=arxiv_id,
            title=title[:500],
            authors=authors,
            year=year,
            abstract=abstract,
            doi=doi,
        )

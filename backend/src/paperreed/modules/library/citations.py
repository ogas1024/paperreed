from __future__ import annotations

from paperreed.modules.library.schemas import CitationFormat, DocumentDTO


def _escape_bibtex(val: str) -> str:
    return val.replace("{", r"\{").replace("}", r"\}").replace("\n", " ").strip()


def _bibtex_entry_type(doc: DocumentDTO) -> str:
    if doc.doc_type == "thesis":
        return "phdthesis"
    if doc.doc_type == "book_chapter":
        return "incollection"
    if doc.doc_type == "preprint":
        return "misc"
    if doc.venue:
        v = doc.venue.lower()
        if any(
            k in v
            for k in (
                "cvpr",
                "iccv",
                "eccv",
                "neurips",
                "nips",
                "icml",
                "iclr",
                "acl",
                "emnlp",
                "aaai",
                "ijcai",
                "sigir",
                "kdd",
                "www",
                "conference",
                "proc",
            )
        ):
            return "inproceedings"
        return "article"
    return "misc" if doc.arxiv_id else "article"


def format_bibtex(doc: DocumentDTO) -> str:
    entry_type = _bibtex_entry_type(doc)
    fields: list[tuple[str, str]] = [
        ("title", "{" + _escape_bibtex(doc.title) + "}"),
    ]
    if doc.authors:
        fields.append(("author", " and ".join(_escape_bibtex(a) for a in doc.authors)))
    if doc.year is not None:
        fields.append(("year", str(doc.year)))
    if doc.venue:
        venue_key = "booktitle" if entry_type == "inproceedings" else "journal"
        fields.append((venue_key, _escape_bibtex(doc.venue)))
    if doc.doi:
        fields.append(("doi", _escape_bibtex(doc.doi)))
    if doc.arxiv_id:
        fields.append(("eprint", _escape_bibtex(doc.arxiv_id)))
        fields.append(("archivePrefix", "arXiv"))

    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
    return f"@{entry_type}{{{doc.citation_key},\n{body}\n}}"


def format_gbt7714(doc: DocumentDTO, index: int) -> str:
    """GB/T 7714-2015 reference format."""
    if doc.authors:
        if len(doc.authors) > 3:
            author_str = ", ".join(doc.authors[:3]) + ", 等"
        else:
            author_str = ", ".join(doc.authors)
    else:
        author_str = "Anonymous"

    type_code = "J"
    if doc.doc_type == "thesis":
        type_code = "D"
    elif _bibtex_entry_type(doc) == "inproceedings":
        type_code = "C"
    elif doc.doc_type == "preprint" or (not doc.venue and doc.arxiv_id):
        type_code = "EB/OL"

    parts = [f"[{index}] {author_str}. {doc.title}[{type_code}]."]
    if doc.venue:
        if doc.year:
            parts.append(f"{doc.venue}, {doc.year}.")
        else:
            parts.append(f"{doc.venue}.")
    elif doc.arxiv_id:
        year_part = f", {doc.year}" if doc.year else ""
        parts.append(f"arXiv:{doc.arxiv_id}{year_part}.")
    elif doc.year:
        parts.append(f"{doc.year}.")
    if doc.doi:
        parts.append(f"DOI:{doc.doi}.")
    return " ".join(parts)


def format_ieee(doc: DocumentDTO, index: int) -> str:
    """IEEE reference format."""
    if doc.authors:
        if len(doc.authors) == 1:
            author_str = doc.authors[0]
        elif len(doc.authors) == 2:
            author_str = f"{doc.authors[0]} and {doc.authors[1]}"
        else:
            author_str = ", ".join(doc.authors[:-1]) + f", and {doc.authors[-1]}"
    else:
        author_str = "Anonymous"

    tail_parts: list[str] = []
    if doc.venue:
        tail_parts.append(
            f"in {doc.venue}" if _bibtex_entry_type(doc) == "inproceedings" else doc.venue
        )
    elif doc.arxiv_id:
        tail_parts.append(f"arXiv preprint arXiv:{doc.arxiv_id}")
    if doc.year:
        tail_parts.append(str(doc.year))
    if doc.doi:
        tail_parts.append(f"doi: {doc.doi}")

    tail = ", ".join(tail_parts)
    if tail:
        return f'[{index}] {author_str}, "{doc.title}," {tail}.'
    return f'[{index}] {author_str}, "{doc.title}."'


def export_citations_text(docs: list[DocumentDTO], fmt: CitationFormat) -> str:
    if not docs:
        return ""
    if fmt == "citation_key":
        return "\n".join(d.citation_key for d in docs)
    if fmt == "latex_cite":
        return "\\cite{" + ", ".join(d.citation_key for d in docs) + "}"
    if fmt == "bibtex":
        return "\n\n".join(format_bibtex(d) for d in docs) + "\n"
    if fmt == "gbt7714":
        return "\n".join(format_gbt7714(d, idx) for idx, d in enumerate(docs, start=1)) + "\n"
    if fmt == "ieee":
        return "\n".join(format_ieee(d, idx) for idx, d in enumerate(docs, start=1)) + "\n"
    return ""

from __future__ import annotations

import base64
import html
from pathlib import Path
from uuid import UUID

from paperreed.modules.parsing.schemas import DocumentBlockDTO
from paperreed.modules.translation.schemas import TranslatedBlockDTO


def render_zh_markdown(
    *,
    doc_title: str,
    blocks: list[DocumentBlockDTO],
    translated_map: dict[UUID, TranslatedBlockDTO],
) -> str:
    """Render reflowed Chinese Markdown preserving headings, math, tables, and figure references."""
    lines: list[str] = [f"# {doc_title}（中文译文）", ""]
    for b in blocks:
        tb = translated_map.get(b.id)
        if b.block_type == "heading":
            lvl = max(2, min(6, (b.heading_level or 1) + 1))
            heading_text = (tb.text_zh if tb and tb.text_zh else b.text_en).strip()
            lines.append(f"{'#' * lvl} {heading_text}")
            lines.append("")
        elif b.block_type == "math":
            formula = (b.latex or b.text_en).strip()
            lines.append(f"$$\n{formula}\n$$")
            lines.append("")
        elif b.block_type == "table":
            lines.append(b.table_html or b.text_en)
            lines.append("")
        elif b.block_type == "figure":
            lines.append(f"![Figure p.{b.page_no}]({b.asset_url or ''})")
            if b.text_en.strip():
                lines.append(f"> {b.text_en.strip()}")
            lines.append("")
        elif b.block_type == "code":
            lines.append(f"```\n{b.text_en}\n```")
            lines.append("")
        elif b.block_type in ("reference", "fallback"):
            lines.append(b.text_en.strip())
            lines.append("")
        else:
            if tb and tb.text_zh and tb.status != "failed":
                lines.append(tb.text_zh.strip())
            else:
                lines.append(f"> [p.{b.page_no} 原文兜底] {b.text_en.strip()}")
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def render_bilingual_markdown(
    *,
    doc_title: str,
    blocks: list[DocumentBlockDTO],
    translated_map: dict[UUID, TranslatedBlockDTO],
) -> str:
    """Render paragraph-aligned English + Chinese Markdown."""
    lines: list[str] = [f"# {doc_title}（双语对照）", ""]
    for b in blocks:
        tb = translated_map.get(b.id)
        if b.block_type == "heading":
            lvl = max(2, min(6, (b.heading_level or 1) + 1))
            zh = (tb.text_zh if tb and tb.text_zh else "").strip()
            title_line = f"{zh} / {b.text_en.strip()}" if zh else b.text_en.strip()
            lines.append(f"{'#' * lvl} {title_line}")
            lines.append("")
        elif b.block_type == "math":
            formula = (b.latex or b.text_en).strip()
            lines.append(f"$$\n{formula}\n$$")
            lines.append("")
        elif b.block_type in ("table", "figure", "code", "reference", "fallback"):
            lines.append(b.table_html or b.text_en.strip())
            lines.append("")
        else:
            if tb and tb.text_zh and tb.status != "failed":
                lines.append(tb.text_zh.strip())
                lines.append("")
            lines.append(f"> **EN (p.{b.page_no})**: {b.text_en.strip()}")
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def _encode_image_data_uri(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    data = path.read_bytes()
    suffix = path.suffix.lower()
    mime = "image/webp" if suffix == ".webp" else "image/png"
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


def render_offline_html(
    *,
    doc_title: str,
    blocks: list[DocumentBlockDTO],
    translated_map: dict[UUID, TranslatedBlockDTO],
    region_image_paths: dict[UUID, Path],
) -> str:
    """Render self-contained offline HTML with inline print CSS & embedded cropped region images."""
    esc_title = html.escape(doc_title)
    body_parts: list[str] = [f"<h1>{esc_title}</h1>"]

    for b in blocks:
        tb = translated_map.get(b.id)
        img_uri = _encode_image_data_uri(region_image_paths.get(b.id))
        page_badge = f'<span class="page-ref">p.{b.page_no}</span>'

        if b.block_type == "heading":
            lvl = max(2, min(6, (b.heading_level or 1) + 1))
            zh = html.escape((tb.text_zh if tb and tb.text_zh else b.text_en).strip())
            body_parts.append(f"<h{lvl}>{zh} {page_badge}</h{lvl}>")
        elif b.block_type == "math":
            formula = html.escape((b.latex or b.text_en).strip())
            body_parts.append(f'<div class="math-block"><code>{formula}</code></div>')
        elif b.block_type == "table":
            if b.table_html:
                body_parts.append(f'<div class="table-wrap">{b.table_html}</div>')
            elif img_uri:
                body_parts.append(
                    f'<figure><img src="{img_uri}" alt="Table p.{b.page_no}" /></figure>'
                )
            else:
                body_parts.append(f"<pre>{html.escape(b.text_en)}</pre>")
        elif b.block_type == "figure":
            cap = html.escape(b.text_en.strip())
            if img_uri:
                body_parts.append(
                    f'<figure><img src="{img_uri}" alt="Figure p.{b.page_no}" />'
                    f"<figcaption>{cap}</figcaption></figure>"
                )
            else:
                body_parts.append(f'<div class="fallback-box">[Figure p.{b.page_no}] {cap}</div>')
        elif b.block_type == "code":
            body_parts.append(f"<pre><code>{html.escape(b.text_en)}</code></pre>")
        elif b.block_type in ("reference", "fallback"):
            if img_uri:
                body_parts.append(
                    f'<figure><img src="{img_uri}" alt="Region p.{b.page_no}" /></figure>'
                )
            body_parts.append(f'<p class="original-only">{html.escape(b.text_en.strip())}</p>')
        else:
            if tb and tb.text_zh and tb.status != "failed":
                flag_html = ""
                if tb.status == "flagged":
                    flag_html = (
                        f' <span class="flag-badge" title="{html.escape(", ".join(tb.flags))}">'
                        "需复核</span>"
                    )
                body_parts.append(
                    f"<p>{html.escape(tb.text_zh.strip())}{flag_html} {page_badge}</p>"
                )
            else:
                img_html = (
                    f'<img src="{img_uri}" alt="Fallback p.{b.page_no}" class="fallback-img" />'
                    if img_uri
                    else ""
                )
                body_parts.append(
                    f'<div class="fallback-box">{img_html}'
                    f"<p><strong>[原文兜底 p.{b.page_no}]</strong> "
                    f"{html.escape(b.text_en.strip())}</p></div>"
                )

    body_html = "\n".join(body_parts)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{esc_title} — 中文译文</title>
  <style>
    :root {{
      color-scheme: light;
      --bg: #FAF9F6;
      --card: #FFFFFF;
      --ink: #1F1E1B;
      --muted: #6B665E;
      --border: #E6E2DA;
      --accent: #2F4F6F;
      --warn: #B26A00;
    }}
    body {{
      font-family: "Noto Serif SC", "Songti SC", "PingFang SC", Georgia, serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.75;
      margin: 0;
      padding: 2rem 1.5rem;
    }}
    main {{
      max-width: 780px;
      margin: 0 auto;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 2.5rem 3rem;
    }}
    h1 {{ font-size: 1.6rem; border-bottom: 1px solid var(--border); padding-bottom: 0.6rem; }}
    h2, h3, h4 {{ color: var(--accent); margin-top: 1.6rem; break-after: avoid; }}
    p {{ margin: 0.75rem 0; text-align: justify; }}
    .page-ref {{
      font-family: ui-monospace, Menlo, monospace;
      font-size: 0.72rem;
      color: var(--muted);
      margin-left: 0.4rem;
    }}
    .flag-badge {{
      font-size: 0.72rem;
      color: var(--warn);
      border: 1px solid var(--warn);
      border-radius: 4px;
      padding: 0 4px;
    }}
    .math-block {{
      background: #F3F1EC;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.75rem 1rem;
      margin: 0.9rem 0;
      overflow-x: auto;
      font-family: ui-monospace, Menlo, monospace;
      break-inside: avoid;
    }}
    .table-wrap {{ overflow-x: auto; margin: 1rem 0; break-inside: avoid; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 0.88rem; }}
    th, td {{ border: 1px solid var(--border); padding: 0.35rem 0.5rem; text-align: left; }}
    figure {{ margin: 1.2rem 0; text-align: center; break-inside: avoid; }}
    figure img, .fallback-img {{ max-width: 100%; height: auto; border: 1px solid var(--border); }}
    figcaption {{ font-size: 0.84rem; color: var(--muted); margin-top: 0.4rem; }}
    .fallback-box {{
      border-left: 3px solid var(--warn);
      background: #FBF0DF;
      padding: 0.6rem 0.9rem;
      margin: 0.8rem 0;
      font-size: 0.9rem;
    }}
    .original-only {{ font-size: 0.88rem; color: var(--muted); }}
    pre {{ background: #F3F1EC; padding: 0.75rem; border-radius: 6px; overflow-x: auto; }}
    @media print {{
      body {{ background: #FFFFFF; padding: 0; }}
      main {{ border: none; padding: 0; max-width: 100%; }}
      @page {{ margin: 18mm 16mm; }}
      .page-ref {{ color: #666; }}
      figure, .math-block, .table-wrap {{ break-inside: avoid; }}
      h1, h2, h3 {{ break-after: avoid; }}
    }}
  </style>
</head>
<body>
  <main>
    {body_html}
  </main>
</body>
</html>
"""

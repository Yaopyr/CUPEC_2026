"""Read a DOCX report and prepare a self-contained HTML preview.

The offline report page uses only Python's standard library so the packaged
application does not depend on Microsoft Word or python-docx.
"""

from __future__ import annotations

import base64
import html
import posixpath
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional
from xml.etree import ElementTree as ET


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

W = f"{{{W_NS}}}"
M = f"{{{M_NS}}}"
A = f"{{{A_NS}}}"
R = f"{{{R_NS}}}"
PKG_REL = f"{{{PKG_REL_NS}}}"


class PreparedReportError(ValueError):
    """Prepared report cannot be found or parsed."""


@dataclass(frozen=True)
class DocxPreview:
    title: str
    html: str
    text: str
    paragraph_count: int
    table_count: int
    image_count: int


def _search_roots() -> list[Path]:
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parents[3]
    roots = [base, base.parent, base.parent.parent, Path.cwd()]
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root.resolve()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def find_prepared_report(
    search_roots: Optional[Iterable[Path]] = None,
) -> Path:
    """Find the one non-temporary DOCX in a nearby ``ai`` directory."""
    candidates: list[Path] = []
    seen: set[str] = set()
    for root in (search_roots or _search_roots()):
        ai_dir = Path(root) / "ai"
        if not ai_dir.is_dir():
            continue
        for path in sorted(ai_dir.glob("*.docx")):
            if not path.is_file() or path.name.startswith("~$"):
                continue
            key = str(path.resolve()).lower()
            if key not in seen:
                seen.add(key)
                candidates.append(path)
    if not candidates:
        raise PreparedReportError(
            "未找到预制实验报告。请将唯一的 DOCX 文件放入程序目录下的 ai 文件夹。"
        )
    if len(candidates) > 1:
        names = "、".join(path.name for path in candidates)
        raise PreparedReportError(
            f"ai 文件夹中发现多个 DOCX：{names}。请只保留一个报告文件。"
        )
    return candidates[0]


def _relationship_images(archive: zipfile.ZipFile) -> dict[str, str]:
    rels_name = "word/_rels/document.xml.rels"
    if rels_name not in archive.namelist():
        return {}
    root = ET.fromstring(archive.read(rels_name))
    result: dict[str, str] = {}
    for rel in root.findall(f"{PKG_REL}Relationship"):
        rel_id = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "")
        if rel_id and target and "://" not in target:
            result[rel_id] = posixpath.normpath(
                posixpath.join("word", target))
    return result


def _data_uri(archive: zipfile.ZipFile, member: str) -> str:
    suffix = Path(member).suffix.lower()
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".tif": "image/tiff",
        ".tiff": "image/tiff",
    }.get(suffix)
    if mime is None:
        return ""
    encoded = base64.b64encode(archive.read(member)).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _run_content(element, image_map: dict[str, str]) -> tuple[str, str]:
    """Return escaped plain text and HTML for one Word element."""
    text_parts: list[str] = []
    html_parts: list[str] = []
    emitted_images: set[str] = set()
    for node in element.iter():
        if node.tag in (f"{W}t", f"{M}t"):
            value = node.text or ""
            text_parts.append(value)
            html_parts.append(html.escape(value))
        elif node.tag == f"{W}tab":
            text_parts.append("\t")
            html_parts.append("&emsp;")
        elif node.tag == f"{W}br":
            if node.attrib.get(f"{W}type") == "page":
                html_parts.append('<div class="page-break"></div>')
            else:
                html_parts.append("<br>")
            text_parts.append("\n")
        elif node.tag == f"{A}blip":
            rel_id = node.attrib.get(f"{R}embed", "")
            member = image_map.get(rel_id)
            if member and member not in emitted_images:
                # The archive is supplied separately below; the placeholder is
                # replaced in _paragraph_html when an image is encountered.
                emitted_images.add(member)
                html_parts.append(
                    f'<span class="image-ref" data-member="{html.escape(member)}"></span>'
                )
    return "".join(text_parts), "".join(html_parts)


def _paragraph_html(
    paragraph,
    image_map: dict[str, str],
    archive: zipfile.ZipFile,
) -> tuple[str, str]:
    text, inner = _run_content(paragraph, image_map)
    # Replace image placeholders with embedded image data.
    for member in sorted(image_map.values()):
        marker = f'<span class="image-ref" data-member="{html.escape(member)}"></span>'
        if marker not in inner:
            continue
        try:
            uri = _data_uri(archive, member)
        except (KeyError, OSError):
            uri = ""
        replacement = (
            f'<img src="{uri}" alt="报告图片">'
            if uri else '<span class="missing-image">[报告图片]</span>'
        )
        inner = inner.replace(marker, replacement)

    style = ""
    ppr = paragraph.find(f"{W}pPr")
    if ppr is not None:
        pstyle = ppr.find(f"{W}pStyle")
        if pstyle is not None:
            style = pstyle.attrib.get(f"{W}val", "").lower()
    if style in {"title", "标题"}:
        inner = f"<h1>{inner}</h1>"
    elif style.startswith("heading1") or style in {"1", "heading 1"}:
        inner = f"<h2>{inner}</h2>"
    elif style.startswith("heading2") or style in {"2", "heading 2"}:
        inner = f"<h3>{inner}</h3>"
    elif style.startswith("heading3") or style in {"3", "heading 3"}:
        inner = f"<h4>{inner}</h4>"
    elif inner:
        inner = f"<p>{inner}</p>"
    return text, inner


def _table_html(
    table,
    image_map: dict[str, str],
    archive: zipfile.ZipFile,
) -> tuple[str, str]:
    rows_html: list[str] = []
    text_parts: list[str] = []
    for row_index, row in enumerate(table.findall(f"{W}tr")):
        cells_html: list[str] = []
        row_text: list[str] = []
        for cell in row.findall(f"{W}tc"):
            parts: list[str] = []
            texts: list[str] = []
            for paragraph in cell.findall(f"{W}p"):
                text, rendered = _paragraph_html(
                    paragraph, image_map, archive)
                texts.append(text)
                if rendered:
                    parts.append(rendered)
            cell_text = "<br>".join(parts) or "&nbsp;"
            tag = "th" if row_index == 0 else "td"
            cells_html.append(f"<{tag}>{cell_text}</{tag}>")
            row_text.append(" ".join(texts).strip())
        rows_html.append("<tr>" + "".join(cells_html) + "</tr>")
        text_parts.append(" | ".join(row_text))
    header = ""
    body = rows_html
    if rows_html:
        header = f"<thead>{rows_html[0]}</thead>"
        body = rows_html[1:]
    rendered_table = (
        f'<table>{header}<tbody>{"".join(body)}</tbody></table>'
    )
    return "\n".join(text_parts), rendered_table


def extract_docx_preview(path: Path) -> DocxPreview:
    """Extract paragraphs, tables, equations and images into HTML."""
    try:
        with zipfile.ZipFile(path) as archive:
            document_xml = archive.read("word/document.xml")
            root = ET.fromstring(document_xml)
            image_map = _relationship_images(archive)
            body = root.find(f"{W}body")
            if body is None:
                raise PreparedReportError("DOCX 缺少正文内容")

            html_blocks: list[str] = []
            text_blocks: list[str] = []
            paragraph_count = 0
            table_count = 0
            image_count = 0
            title = ""

            for block in body:
                if block.tag == f"{W}p":
                    text, rendered = _paragraph_html(
                        block, image_map, archive)
                    if rendered:
                        html_blocks.append(rendered)
                    if text.strip():
                        text_blocks.append(text.strip())
                        if not title and rendered.startswith("<h1>"):
                            title = text.strip()
                    paragraph_count += 1
                    image_count += rendered.count("<img ")
                elif block.tag == f"{W}tbl":
                    text, rendered = _table_html(
                        block, image_map, archive)
                    html_blocks.append(rendered)
                    text_blocks.append(text)
                    table_count += 1
                    image_count += rendered.count("<img ")

            title = title or path.stem
            css = """
            body { color:#1a1a1a; font-family:'Microsoft YaHei UI';
                   font-size:12px; line-height:1.55; margin:4px; }
            h1 { font-size:22px; text-align:center; margin:12px 0 16px; }
            h2 { font-size:17px; margin:16px 0 8px; }
            h3 { font-size:15px; margin:13px 0 7px; }
            h4 { font-size:13px; margin:11px 0 6px; }
            p { margin:6px 0; }
            table { border-collapse:collapse; width:100%; margin:10px 0; }
            th, td { border:1px solid #D9D9D9; padding:5px 6px;
                     vertical-align:middle; }
            th { background:#1F4E79; color:#FFFFFF; font-weight:600; }
            tr:nth-child(even) td { background:#F2F6FA; }
            img { max-width:100%; height:auto; display:block; margin:8px auto; }
            .missing-image { color:#777; font-style:italic; }
            .page-break { height:10px; border-bottom:1px dashed #D9D9D9; }
            """
            rendered_html = (
                "<!doctype html><html><head><meta charset='utf-8'>"
                f"<style>{css}</style></head><body>"
                + "\n".join(html_blocks)
                + "</body></html>"
            )
            return DocxPreview(
                title=title,
                html=rendered_html,
                text="\n".join(text_blocks),
                paragraph_count=paragraph_count,
                table_count=table_count,
                image_count=image_count,
            )
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError) as exc:
        raise PreparedReportError(f"无法读取 DOCX 报告：{exc}") from exc

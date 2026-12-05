"""Jinja2 templates shared by the UI routes."""

from pathlib import Path

from fastapi.templating import Jinja2Templates
from markupsafe import Markup

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def score_class(score: int) -> str:
    return "hi" if score >= 75 else ("mid" if score >= 55 else "lo")


templates.env.filters["score_class"] = score_class


def _inline(text: str) -> str:
    """Escape, then apply **bold** and `code` (enough for the eval report)."""
    import re
    from html import escape

    out = escape(text)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", out)


def report_html(md: str) -> Markup:
    """Render the small Markdown subset run_evals.py writes: headings, tables, bullet lists, paragraphs."""
    html: list[str] = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(set(c) <= set("-: ") for c in cells):
                    rows.append(cells)
                i += 1
            head, *body = rows or [[]]
            html.append('<table class="report"><tr>' + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr>")
            html += ["<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in body]
            html.append("</table>")
            continue
        if line.startswith("- "):
            html.append("<ul class='report'>")
            while i < len(lines) and lines[i].startswith("- "):
                html.append(f"<li>{_inline(lines[i][2:])}</li>")
                i += 1
            html.append("</ul>")
            continue
        if line.startswith("## "):
            html.append(f"<h2>{_inline(line[3:])}</h2>")
        elif line.startswith("# "):
            html.append(f"<h2 style='margin-top:0'>{_inline(line[2:])}</h2>")
        elif line:
            html.append(f"<p class='muted'>{_inline(line)}</p>")
        i += 1
    return Markup("\n".join(html))


templates.env.filters["report_html"] = report_html

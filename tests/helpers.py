"""Shared test helpers."""

from pathlib import Path

from seed.seed import read_role

ROLES_DIR = Path(__file__).resolve().parents[1] / "seed" / "roles"


def seed_roles(client) -> int:
    files = sorted(ROLES_DIR.glob("*.md"))
    for f in files:
        assert client.post("/roles", json=read_role(f)).status_code == 202
    return len(files)


def minimal_pdf(text: str) -> bytes:
    """Build a tiny single-page PDF containing `text` (enough for pypdf to extract)."""
    safe = text.replace("(", "[").replace(")", "]")
    lines = safe.split("\n")
    ops = "BT /F1 11 Tf 14 TL 50 750 Td " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(ops)} >>\nstream\n{ops}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode()

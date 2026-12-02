"""Local acceptance run for paper-core (scholarOS v0.1.5 review checklist).

Drives the INSTALLED wheel over the same JSON-RPC stdin loop the Anna agent uses,
on a synthetic 2-page paper. Offline, no model calls.

  uv build && uv tool install --force ./dist/*.whl
  uv run --with reportlab --with python-docx python tools/acceptance-paper-core.py
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

BIN = shutil.which("paper-core")
CHECK = {"pass": 0, "fail": 0}


def check(label: str, ok: bool, detail: str = "") -> None:
    CHECK["pass" if ok else "fail"] += 1
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  [{detail}]" if detail and not ok else ""))


def make_paper(path: Path) -> None:
    """2-page synthetic paper: page 2 carries the text + the 14/11 chart values."""
    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4
    c.setFont("Helvetica-Bold", 15)
    c.drawString(72, h - 80, "Photometric response of a two-lamp lab rig")
    c.setFont("Helvetica", 11)
    for i, line in enumerate([
        "A. Author and B. Author, Institute of Lighting, 2026",
        "",
        "Abstract. We measured the illuminance of two lamp conditions under a fixed",
        "geometry and report the sample counts and derived ratios below.",
    ]):
        c.drawString(72, h - 110 - i * 16, line)
    c.showPage()
    c.setFont("Helvetica-Bold", 13)
    c.drawString(72, h - 80, "2. Results")
    c.setFont("Helvetica", 11)
    lines = [
        "Under condition A the recorded sample count was 14; under condition B it was 11.",
        "The ratio 14/11 = 1.27 is consistent with the nominal 5 percent drive difference.",
        "",
        "Figure 1. Bar chart of recorded sample counts for conditions A and B",
        "(14 and 11 respectively). Error bars are the standard deviation over 3 runs.",
        "",
        "Table 1. Instrument settings used for both conditions.",
    ]
    for i, line in enumerate(lines):
        c.drawString(72, h - 110 - i * 16, line)
    c.showPage()
    c.save()


class Rpc:
    """One paper-core process, one line-delimited JSON-RPC exchange at a time."""

    def __init__(self, exe: str):
        self.p = subprocess.Popen(
            [exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            encoding="utf-8", bufsize=1,
        )
        self.n = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                       "params": params or {}}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def close(self) -> None:
        self.p.stdin.close()
        self.p.wait(timeout=10)


BIB = """@article{zhang2023,
  author = {Zhang, Wei and Li, Ming},
  title = {Sodium layered oxides for fast charging},
  journal = {Nature Energy},
  year = {2023},
  volume = {8},
  number = {4},
  pages = {301-312},
  doi = {10.1038/s41560-023-01234-5}
}"""

MANUSCRIPT = """Photometric response of a two-lamp lab rig

Abstract. We measured the illuminance of two lamp conditions and report counts.

2. Results

Under condition A the sample count was 14; under condition B it was 11 (Fig. 1).
Figure 1. Bar chart of recorded sample counts for conditions A and B.
Table 1. Instrument settings.
"""


def main() -> int:
    if not BIN:
        print("FAIL  paper-core not on PATH — run `uv tool install ./dist/*.whl` first")
        return 1
    print(f"using {BIN}\n")
    tmp = Path(tempfile.mkdtemp(prefix="papercore-accept-"))
    pdf = tmp / "synthetic-lighting-study.pdf"
    make_paper(pdf)

    rpc = Rpc(BIN)

    def invoke(method: str, **args):
        """paper-core answers {success, data:{text}}; text is JSON for dict results."""
        r = rpc.call("invoke", {"tool": method, "arguments": args})["result"]
        if not r.get("success"):
            raise SystemExit(f"{method} failed: {r}")
        raw = r["data"]["text"]
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return raw

    try:
        init = rpc.call("initialize")["result"]
        check("initialize handshake", init.get("protocolVersion") == "2.0", str(init))

        desc = rpc.call("describe")["result"]
        names = {t["name"] for t in desc.get("tools", [])}
        check("describe exposes the toolbox", len(names) >= 11, f"{sorted(names)}")
        check("health is ready", rpc.call("health")["result"].get("status") == "ready")

        # --- 1. PDF import + page-two text -------------------------------
        parsed = invoke("parse_pdf", path=str(pdf))
        full = parsed.get("text", "")
        check("PDF parses as 2 pages", parsed.get("pages_total") == 2 and parsed.get("pages_read") == 2,
              json.dumps(parsed)[:200])
        check("no empty pages", parsed.get("empty_pages") == [], str(parsed.get("empty_pages")))
        check("page-one text extracted", "Photometric response of a two-lamp lab rig" in full)
        check("page-two text extracted", "2. Results" in full and "condition A the recorded sample count was 14" in full,
              full[:160])
        check("chart values 14 and 11 present", "14" in full and "11" in full, full[:160])
        check("figure/table captions survive", "Figure 1." in full and "Table 1." in full, full[-200:])

        # --- 2. citations, all three styles ------------------------------
        apa = invoke("cite_format", text=BIB, style="apa")
        ieee = invoke("cite_format", text=BIB, style="ieee")
        nat = invoke("cite_format", text=BIB, style="nature")
        check("APA 7 output", "Zhang, W., & Li, M. (2023). Sodium layered oxides for fast charging. "
                              "Nature Energy, 8(4), 301-312. https://doi.org/10.1038/s41560-023-01234-5" in apa, str(apa))
        check("IEEE output", "[1] W. Zhang and M. Li, \"Sodium layered oxides for fast charging,\" "
                             "Nature Energy, vol. 8, no. 4, pp. 301-312, 2023. "
                             "doi: 10.1038/s41560-023-01234-5" in ieee, str(ieee))
        check("Nature output", "Zhang, W. & Li, M. Sodium layered oxides for fast charging. "
                               "Nature Energy 8, 301-312 (2023). "
                               "doi:10.1038/s41560-023-01234-5" in nat, str(nat))

        # --- 3. DOCX export, opened independently ------------------------
        data = invoke("docx_b64", text=MANUSCRIPT, filename="manuscript.docx")
        docx_path = tmp / "manuscript.docx"
        docx_path.write_bytes(base64.b64decode(data["b64"]))
        check("DOCX bytes are a zip (PK..)", docx_path.read_bytes()[:2] == b"PK")

        import docx  # python-docx, independent of paper-core
        reopened = docx.Document(str(docx_path))
        body = "\n".join(p.text for p in reopened.paragraphs)
        check("DOCX reopens in python-docx", len(reopened.paragraphs) > 0, str(len(reopened.paragraphs)))
        check("DOCX keeps the manuscript text",
              "Photometric response of a two-lamp lab rig" in body and "14" in body and "11" in body, body[:200])

        # --- 4. compliance ------------------------------------------------
        comp = invoke("compliance", text=MANUSCRIPT)
        comp = comp if isinstance(comp, str) else json.dumps(comp)
        check("compliance flags no false missing figure", "missing 1" not in comp, comp[:200])
    finally:
        rpc.close()

    print(f"\n{CHECK['pass']} passed, {CHECK['fail']} failed — artifacts in {tmp}")
    return 0 if CHECK["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

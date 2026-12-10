"""Cross-check a first-read polar transcription against machine OCR, cell by cell.

Independent machine reading used as a transcription QA step (docs/modules/benchmarks.md). The
OCR output is never used as data: every flagged cell must be re-read by eye on a zoomed crop.

Usage (tesseract 5 and PyMuPDF are external tools, not project dependencies)::

    python3 -I -c "import pymupdf; d=pymupdf.open('src.pdf'); d[7].get_pixmap(dpi=300).save('p008.png')"
    tesseract p008.png ocr_p008 --psm 6 -c tessedit_char_whitelist="0123456789.-x R="
    python3 -I validation/benchmarks/tools/ocr_crosscheck.py FIRST_READ.txt ocr_p008.txt [...]

OCR file names must contain the PDF page number as ``p<NNN>``; the first-read file's
``@table ... pdf_page N`` lines select the rows of that page. Digit strings are compared exactly;
sign-only differences are reported separately (OCR often loses '-' or reads '.' as '-'); a
first-read row with no OCR row sharing at least 3 digit strings is reported UNMATCHED.
"""

from __future__ import annotations

import re
import sys


def main(first: str, ocrfiles: list[str]) -> int:
    rows: dict[int, list[list[str]]] = {}
    page = None
    with open(first, encoding="utf-8") as f:
        for line in f:
            if line.startswith("@table"):
                page = int(re.search(r"pdf_page (\d+)", line).group(1))
                rows.setdefault(page, [])
            elif line.strip() and line[0] not in "#@" and page is not None:
                rows[page].append([x for x in line.split() if x != "-"])

    def dig(t: str) -> str:
        return re.sub(r"\D", "", t).lstrip("0") or "0"

    tot = agree = 0
    issues = []
    for fn in ocrfiles:
        p = int(re.search(r"p0*(\d+)", fn).group(1))
        with open(fn, encoding="utf-8") as f:
            ocr = [ln.split() for ln in f if re.search(r"\d", ln) and "x" not in ln]
        for a in rows.get(p, []):
            da = [dig(x) for x in a]
            best = max(ocr, key=lambda b, da=da: sum(x == dig(y) for x, y in zip(da, b, strict=False)))
            if sum(x == dig(y) for x, y in zip(da, best, strict=False)) < 3:
                issues.append(f"p{p} UNMATCHED {a}")
                tot += len(a)
                continue
            for k, x in enumerate(a):
                tot += 1
                y = best[k] if k < len(best) else None
                if y is None:
                    issues.append(f"p{p} MISSING col{k} {x} row={a}")
                elif da[k] != dig(y):
                    issues.append(f"p{p} DIGITS col{k} first={x} ocr={y} row={a}")
                elif x.startswith("-") != y.startswith("-"):
                    issues.append(f"p{p} SIGN col{k} first={x} ocr={y} row={a}")
                else:
                    agree += 1
    print("\n".join(issues))
    print(f"values {tot}, exact agreement {agree}, flagged {tot - agree}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2:]))

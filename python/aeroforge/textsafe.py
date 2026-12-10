"""Text from projects made safe for a terminal or a log line (round-5 re-check, O15).

Project files are data: a crafted ``project.json`` or directory name can hold terminal
control sequences (``ESC ]0;…BEL`` sets the window title, ``ESC [2J`` clears the screen) or a
newline that forges a log line. :func:`printable` escapes every control character (C0, DEL,
C1) and the Unicode bidirectional overrides as ``\\xNN``/``\\uNNNN``, so the text is shown, not
executed. JSON output (``json.dumps`` with its default ``ensure_ascii``) is already escaped.
"""

from __future__ import annotations

__all__ = ["printable"]

# bidi embeddings/overrides/isolates and marks: can reorder what a terminal shows
_BIDI = frozenset({0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
                   0x2066, 0x2067, 0x2068, 0x2069})


def printable(text: object, *, newlines: bool = False) -> str:
    """``str(text)`` with control characters escaped. Tabs are kept; newlines only when
    ``newlines`` is true (multi-line terminal output, never a log line)."""
    s = str(text)
    out = []
    for ch in s:
        o = ord(ch)
        if ch == "\t" or (ch == "\n" and newlines):
            out.append(ch)
        elif o < 0x20 or 0x7F <= o <= 0x9F:
            out.append(f"\\x{o:02x}")
        elif o in _BIDI:
            out.append(f"\\u{o:04x}")
        else:
            out.append(ch)
    return "".join(out)

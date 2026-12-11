"""Text from projects made safe for a terminal or a log line (round-5 re-check, O15).

Project files are data: a crafted ``project.json`` or directory name can hold terminal
control sequences (``ESC ]0;…BEL`` sets the window title, ``ESC [2J`` clears the screen) or a
newline that forges a log line. :func:`printable` escapes every control character (C0, DEL,
C1) and the Unicode bidirectional overrides as ``\\xNN``/``\\uNNNN``, so the text is shown, not
executed. JSON output (``json.dumps`` with its default ``ensure_ascii``) is already escaped.
"""

from __future__ import annotations

import logging
import numbers

__all__ = ["PrintableLogFilter", "printable"]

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


class PrintableLogFilter(logging.Filter):
    """A handler filter that escapes control characters in every log record (RW21).

    Installed on the server's log handlers so that text from requests or projects that ends
    up in a log message, its arguments or an exception (uvicorn logs the traceback of an
    unhandled error) reaches the terminal escaped. String arguments are escaped with their
    newlines (one argument cannot forge a line); the message template, which is code, and a
    formatted traceback, which is multi-line by nature, keep theirs. Arguments other than
    numbers, booleans and None (an exception, a path, any object) are replaced by their
    escaped ``str()`` (RW24), so ``%s`` shows the same text, escaped; numbers (any
    ``numbers.Number`` whose ``str()`` needs no escaping) stay numbers for ``%d``/``%f``. A
    message that is not a string is replaced by its escaped ``str()``; a ``str()`` that
    raises becomes a placeholder, never an error in the logging call (RW30).
    """

    @staticmethod
    def _text(a: object) -> str:
        """``str(a)``, or a placeholder if it raises: the filter never makes the logging
        call raise into its caller (RW30)."""
        try:
            return str(a)
        except Exception:
            return f"<unprintable {printable(type(a).__name__)}>"

    @classmethod
    def _arg(cls, a: object) -> object:
        if a is None:
            return a
        text = cls._text(a)
        # A number (int, float, bool, numpy.int64, Decimal...) stays a number, so %d and %f
        # keep working, unless its str() has something to escape (e.g. an int subclass with
        # its own __str__): then it becomes that text, escaped (RW30).
        if isinstance(a, numbers.Number) and printable(text) == text:
            return a
        return printable(text)

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = printable(self._text(record.msg), newlines=True)
        if isinstance(record.args, tuple):
            record.args = tuple(self._arg(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: self._arg(v) for k, v in record.args.items()}
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = printable(record.exc_text, newlines=True)
        if record.stack_info:
            record.stack_info = printable(record.stack_info, newlines=True)
        return True

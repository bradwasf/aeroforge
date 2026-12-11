/**
 * Incremental NDJSON parser for streamed responses (`application/x-ndjson`): feed decoded
 * text chunks as they arrive; every complete line is parsed and handed to `onValue`. Blank
 * lines are skipped; a line that is not JSON is reported through `onError` and skipped.
 */
export interface NdjsonParser {
  push(chunk: string): void;
  /** Flush a final line without a trailing newline. */
  end(): void;
}

export function ndjsonParser(onValue: (v: unknown) => void, onError: (line: string) => void = () => {}): NdjsonParser {
  let buf = '';
  const line = (l: string) => {
    const t = l.trim();
    if (!t) return;
    try {
      onValue(JSON.parse(t));
    } catch {
      onError(t);
    }
  };
  return {
    push(chunk) {
      buf += chunk;
      let i = buf.indexOf('\n');
      while (i >= 0) {
        line(buf.slice(0, i));
        buf = buf.slice(i + 1);
        i = buf.indexOf('\n');
      }
    },
    end() {
      line(buf);
      buf = '';
    },
  };
}

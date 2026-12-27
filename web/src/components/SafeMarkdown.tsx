import type { ReactNode } from "react";

/**
 * Safe inline/block markdown renderer for model & restaurant text.
 * Uses pure React nodes (no dangerouslySetInnerHTML), with images and external links disabled.
 */
function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  // Matches **bold**, __bold__, `code`, or *italic*
  const pattern = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*\n]+\*)/g;
  let lastIdx = 0;
  let match: RegExpExecArray | null;
  let idx = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIdx) {
      nodes.push(text.slice(lastIdx, match.index));
    }
    const token = match[0];
    const k = `${keyPrefix}-${idx++}`;
    if ((token.startsWith("**") && token.endsWith("**")) || (token.startsWith("__") && token.endsWith("__"))) {
      nodes.push(
        <strong key={k} className="font-semibold text-slate-900 dark:text-white">
          {token.slice(2, -2)}
        </strong>
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code key={k} className="px-1 py-0.5 rounded bg-slate-200/80 dark:bg-slate-700/80 font-mono text-[12px] text-slate-800 dark:text-slate-100">
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("*") && token.endsWith("*")) {
      nodes.push(
        <em key={k} className="italic">
          {token.slice(1, -1)}
        </em>
      );
    } else {
      nodes.push(token);
    }
    lastIdx = pattern.lastIndex;
  }

  if (lastIdx < text.length) {
    nodes.push(text.slice(lastIdx));
  }
  return nodes;
}

export function SafeMarkdown({ content }: { content: string }) {
  const lines = content.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const rawLine = lines[i];
    const trimmed = rawLine.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    // Headings
    const headingMatch = /^(#{1,3})\s+(.*)$/.exec(trimmed);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const cls =
        level === 1
          ? "text-base font-bold text-slate-900 dark:text-white mt-2 mb-1"
          : level === 2
          ? "text-sm font-bold text-slate-900 dark:text-white mt-2 mb-1"
          : "text-sm font-semibold text-slate-800 dark:text-slate-200 mt-1.5 mb-0.5";
      blocks.push(
        <div key={`h-${i}`} className={cls}>
          {renderInline(headingMatch[2], `h-${i}`)}
        </div>
      );
      i++;
      continue;
    }

    // Numbered list or bullet list (preserve actual source number, handle nested indentation)
    const isOrdered = /^\d+\.\s+/.test(trimmed);
    const isUnordered = /^[-*•]\s+/.test(trimmed);
    if (isOrdered || isUnordered) {
      const items: { indent: number; ordered: boolean; label: string; text: string; lineIdx: number }[] = [];
      while (i < lines.length) {
        const l = lines[i];
        const t = l.trim();
        if (!t) break;
        const oMatch = /^(\d+)\.\s+(.*)$/.exec(t);
        const uMatch = /^[-*•]\s+(.*)$/.exec(t);
        if (!oMatch && !uMatch) break;
        const leadingSpaces = l.length - l.trimStart().length;
        items.push({
          indent: leadingSpaces >= 2 ? 1 : 0,
          ordered: Boolean(oMatch),
          label: oMatch ? `${oMatch[1]}.` : "•",
          text: oMatch ? oMatch[2] : uMatch![1],
          lineIdx: i,
        });
        i++;
      }

      blocks.push(
        <div key={`list-${items[0].lineIdx}`} className="space-y-1.5 my-1.5">
          {items.map((item, idx) => (
            <div
              key={`li-${item.lineIdx}-${idx}`}
              className={`flex gap-2 leading-relaxed ${item.indent > 0 ? "pl-5 text-[13px] text-slate-700" : ""}`}
            >
              <span className="shrink-0 font-semibold text-twiggy-600 select-none min-w-[1.25rem]">
                {item.label}
              </span>
              <div className="min-w-0 flex-1">{renderInline(item.text, `li-${item.lineIdx}`)}</div>
            </div>
          ))}
        </div>
      );
      continue;
    }

    // Regular paragraph (group consecutive plain lines)
    const paraLines: string[] = [];
    const startIdx = i;
    while (i < lines.length) {
      const t = lines[i].trim();
      if (!t || /^(#{1,3})\s+/.test(t) || /^\d+\.\s+/.test(t) || /^[-*•]\s+/.test(t)) {
        break;
      }
      paraLines.push(t);
      i++;
    }
    blocks.push(
      <p key={`p-${startIdx}`} className="leading-relaxed my-1">
        {paraLines.map((pl, pIdx) => (
          <span key={`pl-${startIdx}-${pIdx}`}>
            {pIdx > 0 && <br />}
            {renderInline(pl, `p-${startIdx}-${pIdx}`)}
          </span>
        ))}
      </p>
    );
  }

  return <div className="space-y-1 break-words">{blocks}</div>;
}

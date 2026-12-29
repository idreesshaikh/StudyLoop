import type { ReactNode } from "react";

const BULLET_LINE = /^\s*[-*•]\s+(.*)$/;
const NUMBERED_LINE = /^\s*(\d+)[.)]\s+(.*)$/;
const HEADING_LINE = /^\s*#{1,6}\s+(.*)$/;
const FENCE_LINE = /^\s*```[^`]*$/;
const BLOCK_START = [FENCE_LINE, HEADING_LINE, BULLET_LINE, NUMBERED_LINE];

/** The papers a reply names, by the words it uses for them. */
export type Citations = Record<string, string | null>;

/** Bold, italics and code, and a link on each paper that has an address. */
function Inline({ text, citations }: { text: string; citations: Citations }) {
  const styled = text.split(/(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`)/g).map((part, i) =>
    /^\*\*[^*\n]+\*\*$/.test(part) ? <strong key={i}>{part.slice(2, -2)}</strong> :
    /^\*[^*\n]+\*$/.test(part) ? <em key={i}>{part.slice(1, -1)}</em> :
    /^`[^`\n]+`$/.test(part) ? <code key={i}>{part.slice(1, -1)}</code> : part);
  return <>{styled.map((part, i) => (typeof part === "string" ? <span key={i}>{linked(part, citations)}</span> : part))}</>;
}

function linked(text: string, citations: Citations): ReactNode[] {
  const parts: ReactNode[] = [text];
  for (const [name, href] of Object.entries(citations)) {
    const at = parts.findIndex((part) => typeof part === "string" && part.includes(name));
    if (!href || at < 0) continue;
    const [before, ...after] = (parts[at] as string).split(name);
    parts.splice(at, 1, before, <a key={name} href={href} target="_blank" rel="noreferrer" className="text-accent hover:underline">{name}</a>, after.join(name));
  }
  return parts;
}

/** The small Markdown subset replies are written in. It becomes React elements, so HTML
 * from the model stays inert. A heading is a bold line: it must not join the page's outline. */
export function ReplyText({ text, citations = {} }: { text: string; citations?: Citations }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const inline = (part: string) => <Inline text={part} citations={citations} />;
  const blocks = [];
  let index = 0;
  while (index < lines.length) {
    const start = index;
    const line = lines[index++];
    if (!line.trim()) continue;
    if (FENCE_LINE.test(line)) {
      const code = [];
      while (index < lines.length && !FENCE_LINE.test(lines[index])) code.push(lines[index++]);
      if (index < lines.length) index++;
      blocks.push(<pre key={start} className="whitespace-pre-wrap rounded-control bg-fill p-3 [overflow-wrap:anywhere]"><code>{code.join("\n")}</code></pre>);
      continue;
    }
    const heading = HEADING_LINE.exec(line);
    if (heading) {
      blocks.push(<p key={start} className="font-semibold">{inline(heading[1])}</p>);
      continue;
    }
    const numbered = NUMBERED_LINE.exec(line);
    if (numbered || BULLET_LINE.test(line)) {
      const pattern = numbered ? NUMBERED_LINE : BULLET_LINE;
      const items = [];
      let next = pattern.exec(line);
      let lineIndex = start;
      while (next) {
        items.push(<li key={lineIndex}>{inline(numbered ? next[2] : next[1])}</li>);
        next = pattern.exec(lines[++lineIndex] ?? "");
      }
      index = lineIndex;
      blocks.push(numbered ? (
        <ol key={start} start={Number(numbered[1])} className="list-decimal space-y-1 pl-5">{items}</ol>
      ) : (
        <ul key={start} className="list-disc space-y-1 pl-5">{items}</ul>
      ));
      continue;
    }
    const paragraph = [line];
    while (lines[index]?.trim() && !BLOCK_START.some((pattern) => pattern.test(lines[index]))) paragraph.push(lines[index++]);
    blocks.push(<p key={start} className="whitespace-pre-wrap">{inline(paragraph.join("\n"))}</p>);
  }
  return <div className="flex min-w-0 flex-col gap-3 [overflow-wrap:anywhere]">{blocks}</div>;
}

import type { ReactNode } from "react";
import type { ReviewSection } from "@/lib/protocolFormat";

/** One section of a long dialog: its heading (`id`), a line about all of it, and label and value rows. */
export function Section({ id, heading, note, items = [], children }: {
  id: string;
  heading: string;
  note?: string;
  items?: ReviewSection["items"];
  children?: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3">
      <h3 id={id} tabIndex={-1} className="type-subhead text-text outline-none">
        {heading}
      </h3>
      {note && <p className="type-note text-text-muted">{note}</p>}
      {items.length > 0 && !items.some((item) => item.label) ? (
        <ul className="flex flex-col gap-1.5">
          {items.map((item, i) => (
            <li key={i} className="type-body text-text [overflow-wrap:anywhere]">
              {item.text}
              {item.detail && <span className="mt-0.5 block type-note text-text-muted">{item.detail}</span>}
            </li>
          ))}
        </ul>
      ) : (
        items.length > 0 && (
          <dl className="grid grid-cols-1 gap-y-3 sm:grid-cols-[minmax(0,9.5rem)_minmax(0,1fr)] sm:gap-x-6">
            {items.map((item, i) => (
              /* On a phone each label sits on its own value, with the next pair further away; wider, both share the grid. */
              <div key={i} className="flex flex-col gap-0.5 sm:contents">
                <dt className="type-body text-text-muted">{item.label}</dt>
                <dd className="min-w-0">
                  <span dir={item.written ? "auto" : undefined} className="block type-body whitespace-pre-wrap text-text [overflow-wrap:anywhere]">
                    {item.text}
                  </span>
                  {item.detail && (
                    <span dir={item.written ? "auto" : undefined} className="mt-0.5 block type-note text-text-muted [overflow-wrap:anywhere]">
                      {item.detail}
                    </span>
                  )}
                </dd>
              </div>
            ))}
          </dl>
        )
      )}
      {children}
    </section>
  );
}

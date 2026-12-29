import * as React from "react";
import { cn } from "@/lib/cn";

/* Plain table primitives: hairline row rules, tabular numerals, no motion. The
 * outer columns end where the text around the table does. */
export const THead = (props: React.HTMLAttributes<HTMLTableSectionElement>) => (
  <thead {...props} />
);

export const TBody = (props: React.HTMLAttributes<HTMLTableSectionElement>) => (
  <tbody {...props} />
);

export const TR = ({ className, ...props }: React.HTMLAttributes<HTMLTableRowElement>) => (
  <tr className={cn("border-b border-border last:border-b-0", className)} {...props} />
);

/* A column header is a caption; a row header reads as the values beside it. */
export const TH = ({ className, ...props }: React.ThHTMLAttributes<HTMLTableCellElement>) => (
  <th
    className={cn(
      "px-4 py-2.5 text-left first:pl-0 last:pr-0",
      props.scope?.startsWith("row") ? "type-body font-normal text-text" : "type-caption font-medium text-text-muted",
      className,
    )}
    {...props}
  />
);

export const TD = ({ className, ...props }: React.TdHTMLAttributes<HTMLTableCellElement>) => (
  <td className={cn("px-4 py-2.5 align-middle text-text first:pl-0 last:pr-0", className)} {...props} />
);

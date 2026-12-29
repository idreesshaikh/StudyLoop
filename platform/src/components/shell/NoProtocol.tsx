import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { EmptyState } from "./EmptyState";
import { Surface } from "./Surface";

/* A page that needs a protocol first: what one makes possible here, and the way to it. */
export function NoProtocol({ page, line }: { page: string; line: string }) {
  return (
    <Surface label={page}>
      <EmptyState
        title="No protocol yet"
        line={line}
        action={
          <Button asChild>
            <Link to={{ search: "?tab=protocol" }}>Open Protocol</Link>
          </Button>
        }
      />
    </Surface>
  );
}

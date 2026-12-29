import { Component, type ReactNode } from "react";
import { PageMessage } from "@/components/shell/PageMessage";
import { Button } from "@/components/ui/button";

/* One broken page must not take the app with it: the bar stays, and the
 * page says what to do. Remounted by its `key` when the address changes. */
export class PageErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <PageMessage
        title="This page couldn’t be shown"
        line="Your work is saved on the server. Reload to try again."
        action={<Button onClick={() => location.reload()}>Reload</Button>}
      />
    );
  }
}

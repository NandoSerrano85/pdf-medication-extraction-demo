import { Component, type ReactNode } from "react";

// If a screen fails to draw (for example on a packet whose data is not in the
// expected shape), show a plain message with a way back. Without this the
// whole page goes blank.
export class CrashGuard extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  render(): ReactNode {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="crash" role="alert">
        <h1>This screen could not be shown</h1>
        <p>
          Nothing you confirmed or changed was lost. Reload to go back to your list. If it
          happens again on the same packet, tell your administrator which packet it was.
        </p>
        <button type="button" className="btn primary" onClick={() => window.location.reload()}>
          Reload
        </button>
      </main>
    );
  }
}

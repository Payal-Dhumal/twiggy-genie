import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, message: error.message || "Unexpected UI error." };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Twiggy Genie UI error:", error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-[240px] flex flex-col items-center justify-center p-6 text-center bg-white rounded-xl border border-red-200 m-4">
          <h2 className="text-base font-semibold text-slate-900 mb-1">Something went wrong</h2>
          <p className="text-xs text-slate-500 mb-4 max-w-md">{this.state.message}</p>
          <button
            type="button"
            onClick={() => this.setState({ hasError: false, message: "" })}
            className="px-4 py-2 rounded-lg bg-[#c2410c] text-white text-xs font-medium hover:bg-[#9a3412] focus:outline-none focus:ring-2 focus:ring-orange-500"
          >
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

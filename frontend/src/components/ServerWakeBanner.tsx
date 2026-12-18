"use client";

import { Loader2, CheckCircle2, AlertTriangle, RefreshCw } from "lucide-react";

export type ServerStatus = "waking" | "online" | "error";

interface ServerWakeBannerProps {
  status: ServerStatus;
  errorMessage?: string;
  onRetry: () => void;
}

export function ServerWakeBanner({
  status,
  errorMessage,
  onRetry,
}: ServerWakeBannerProps) {
  if (status === "online") {
    return (
      <div className="inline-flex items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700">
        <CheckCircle2 className="h-3.5 w-3.5" />
        Backend Online
      </div>
    );
  }

  if (status === "waking") {
    return (
      <div className="inline-flex items-center gap-2 rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        Waking free Render server (~30–60s)...
      </div>
    );
  }

  return (
    <div className="inline-flex items-center gap-2 rounded-full border border-rose-200 bg-rose-50 px-3 py-1 text-xs font-medium text-rose-700">
      <AlertTriangle className="h-3.5 w-3.5" />
      <span>{errorMessage || "Server unreachable"}</span>
      <button
        type="button"
        onClick={onRetry}
        className="ml-1 inline-flex items-center gap-1 underline hover:text-rose-900"
      >
        <RefreshCw className="h-3 w-3" />
        Retry
      </button>
    </div>
  );
}

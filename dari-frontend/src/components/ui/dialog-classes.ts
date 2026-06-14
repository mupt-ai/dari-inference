import { cn } from "@/lib/utils";

export const DIALOG_OVERLAY_CLASS = cn(
  "fixed inset-0 z-50 bg-black/70 backdrop-blur-sm",
  "data-[state=open]:animate-in data-[state=closed]:animate-out",
  "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0"
);

export const DIALOG_CONTENT_CLASS = cn(
  "fixed left-1/2 top-1/2 z-50 w-full -translate-x-1/2 -translate-y-1/2",
  "bg-card p-6 shadow-lg focus:outline-none",
  "data-[state=open]:animate-in data-[state=closed]:animate-out",
  "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
  "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95"
);

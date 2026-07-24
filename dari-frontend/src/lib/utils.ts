import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

export function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export async function copyTextToClipboard(value: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // Fall back below for browsers that block the async Clipboard API.
    }
  }

  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.top = "0";
  textarea.style.left = "0";
  textarea.style.opacity = "0";
  // Mount inside an open modal's focus trap; a body-mounted textarea gets its
  // focus (and selection) stolen back before execCommand runs. If focus isn't
  // inside the dialog (e.g. writeText failed after an await), fall back to the
  // topmost open dialog before using body.
  const activeElement =
    document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const openDialogs = document.querySelectorAll<HTMLElement>(
    "[role='dialog'][data-state='open']"
  );
  const host =
    activeElement?.closest<HTMLElement>("[role='dialog']") ??
    openDialogs[openDialogs.length - 1] ??
    document.body;
  host.appendChild(textarea);
  try {
    textarea.focus();
    textarea.select();
    textarea.setSelectionRange(0, value.length);
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    host.removeChild(textarea);
    activeElement?.focus();
  }
}

export function formatUsd(
  value: string | number,
  maximumFractionDigits = 2
): string {
  const amount = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(amount)) return "$0.00";
  if (maximumFractionDigits <= 2 && amount > 0 && amount < 0.01) {
    return "<$0.01";
  }
  return amount.toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits,
  });
}

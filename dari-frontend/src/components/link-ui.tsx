import type { ComponentType, FormEvent, ReactNode } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Plus, X } from "lucide-react";

import { HelpTooltip } from "@/components/EvalFormSections";
import {
  DIALOG_CONTENT_CLASS,
  DIALOG_OVERLAY_CLASS,
} from "@/components/ui/dialog-classes";
import { cn } from "@/lib/utils";

// The pieces of the Dari Link pages (gateway `src/link/endpoints.ts`), so
// the app's plans, keys, and connected apps look the same as Link's.

/** A bordered list of rows, divided by rules. */
export function LinkList({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "overflow-hidden rounded-md border border-border [&>*+*]:border-t [&>*+*]:border-border",
        className,
      )}
    >
      {children}
    </div>
  );
}

/** A row: its mark, its name over a faint detail, and what sits at its end. */
export function LinkRow({
  icon,
  title,
  detail,
  children,
  className,
}: {
  icon: ReactNode;
  title: ReactNode;
  detail?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex min-h-[52px] items-center gap-2.5 py-2 pl-3 pr-2",
        className,
      )}
    >
      {icon}
      <span className="min-w-0 flex-1">
        <strong className="block truncate text-[13px] font-[550] leading-snug text-foreground">
          {title}
        </strong>
        {detail ? (
          <small className="block truncate text-xs leading-snug text-faint">
            {detail}
          </small>
        ) : null}
      </span>
      {children}
    </div>
  );
}

/** A small badge: amber for a warning, mint when `ok`, grey when `neutral`. */
export function LinkBadge({
  ok = false,
  neutral = false,
  children,
}: {
  ok?: boolean;
  neutral?: boolean;
  children: ReactNode;
}) {
  return (
    <span
      className={cn(
        "ml-1 inline-block whitespace-nowrap rounded border px-[5px] py-px align-[1px] text-[11px] font-[550] leading-snug",
        neutral
          ? "border-border bg-foreground/[0.04] font-normal text-muted-foreground"
          : ok
            ? "border-brand/40 bg-brand/10 text-brand"
            : "border-warning/40 bg-warning/10 text-warning",
      )}
    >
      {children}
    </span>
  );
}

/** A thin usage bar, red once full; `tick` marks a limit, in percent. */
export function LinkMeter({
  percent,
  tick,
  label,
  className,
}: {
  percent: number;
  tick?: number | null;
  label: string;
  className?: string;
}) {
  const full = percent >= 100;
  return (
    <span
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.min(100, Math.round(percent))}
      className={cn(
        "relative block h-1 rounded-full bg-foreground/[0.08]",
        className,
      )}
    >
      <span
        className={cn(
          "block h-full rounded-full",
          full ? "bg-[#d64548]" : "bg-brand",
        )}
        style={{ width: `${Math.max(1, Math.min(100, percent))}%` }}
      />
      {tick != null ? (
        <i
          aria-hidden="true"
          className="absolute -top-[3px] -ml-px h-2.5 w-0.5 rounded-[1px] bg-foreground"
          style={{ left: `${Math.min(tick, 100)}%` }}
        />
      ) : null}
    </span>
  );
}

/** A quiet action under a list: "Add A Plan". */
export function LinkQuietButton({
  icon: Icon,
  children,
  onClick,
  disabled,
  label,
}: {
  icon?: ComponentType<{ className?: string }>;
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  label?: string;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
      className="inline-flex items-center gap-1.5 text-[13px] text-faint transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
    >
      {Icon ? <Icon className="size-[13px]" /> : null}
      {children}
    </button>
  );
}

/** A row's own small outlined action: a coding agent's Add. */
export function LinkRowButton({
  icon: Icon,
  children,
  onClick,
  label,
}: {
  icon?: ComponentType<{ className?: string }>;
  children: ReactNode;
  onClick: () => void;
  label?: string;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md border border-border bg-background pl-2 pr-2.5 text-xs font-[550] text-foreground transition-colors hover:border-foreground/30 hover:bg-foreground/[0.06] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
    >
      {Icon ? <Icon className="size-3.5 text-muted-foreground" /> : null}
      {children}
    </button>
  );
}

/** A list's last row that adds to it: "+ Add API Key". */
export function LinkAddRow({
  children,
  onClick,
}: {
  children: ReactNode;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex min-h-[44px] w-full items-center gap-2.5 pl-3 pr-3 text-left text-[13px] text-muted-foreground transition-colors hover:bg-foreground/5 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
    >
      <span className="inline-flex size-5 shrink-0 items-center justify-center">
        <Plus className="size-4" aria-hidden="true" />
      </span>
      {children}
    </button>
  );
}

/** A small faint label over a list. */
export function LinkLabel({ children }: { children: ReactNode }) {
  return <p className="mb-2 mt-5 text-xs text-faint first:mt-0">{children}</p>;
}

/** A square icon button at a row's end, as Link's remove. */
export function LinkIconButton({
  label,
  icon: Icon,
  onClick,
  disabled,
}: {
  label: string;
  icon: ComponentType<{ className?: string }>;
  onClick: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
      className="inline-flex size-7 shrink-0 items-center justify-center rounded-md text-faint transition-colors hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
    >
      <Icon className="size-4" />
    </button>
  );
}

/** An app's tile: the first letter of its name, or an icon. */
export function LinkTile({
  name,
  children,
}: {
  name?: string;
  children?: ReactNode;
}) {
  return (
    <span
      aria-hidden="true"
      className="inline-flex size-7 shrink-0 items-center justify-center rounded-md border border-input bg-background text-[13px] font-[550] text-foreground [&_svg]:size-3.5 [&_svg]:text-muted-foreground"
    >
      {children ?? (name ?? "").trim().charAt(0).toUpperCase()}
    </span>
  );
}

/** The alert Link shows a failure in. */
export function LinkAlert({ children }: { children: ReactNode }) {
  return (
    <div
      role="alert"
      className="mb-4 rounded-md border border-[#d64548]/50 bg-[#d64548]/10 px-3 py-2.5 text-[13px] text-foreground"
    >
      {children}
    </div>
  );
}

/**
 * Link's popup sheet: the mark on top with Close, one heading, the body, and
 * one full-width button at the bottom.
 */
export function LinkSheet({
  title,
  help,
  icon,
  onClose,
  busy = false,
  footer,
  onSubmit,
  children,
}: {
  title: string;
  help?: ReactNode;
  // A tile over a centered heading, as Link's one-step pages.
  icon?: ReactNode;
  onClose: () => void;
  busy?: boolean;
  footer?: ReactNode;
  onSubmit?: (event: FormEvent<HTMLFormElement>) => void;
  children: ReactNode;
}) {
  const body = (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-4 pt-7">
        {icon ? (
          <div className="mb-5 flex justify-center">
            <span className="inline-flex size-12 items-center justify-center rounded-md border border-input bg-background">
              {icon}
            </span>
          </div>
        ) : null}
        <div
          className={cn(
            "mb-5 flex items-center gap-1.5",
            icon && "mb-2 justify-center",
          )}
        >
          <DialogPrimitive.Title className="text-xl font-[550] leading-snug tracking-[-0.02em]">
            {title}
          </DialogPrimitive.Title>
          {help ? (
            <HelpTooltip label={`About ${title}`}>{help}</HelpTooltip>
          ) : null}
        </div>
        {children}
      </div>
      {footer ? <div className="shrink-0 px-6 pb-6 pt-2">{footer}</div> : null}
    </>
  );
  return (
    <DialogPrimitive.Root
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={DIALOG_OVERLAY_CLASS} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className={cn(
            DIALOG_CONTENT_CLASS,
            "flex max-h-[90vh] max-w-[400px] flex-col overflow-hidden p-0",
          )}
        >
          <div className="relative flex h-[52px] shrink-0 items-center justify-center border-b border-border">
            <img src="/logo-mark.svg" alt="" className="size-6" />
            <DialogPrimitive.Close asChild>
              <button
                type="button"
                aria-label="Close"
                disabled={busy}
                className="absolute right-3 top-2.5 inline-flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <X className="size-4" aria-hidden="true" />
              </button>
            </DialogPrimitive.Close>
          </div>
          {onSubmit ? (
            <form onSubmit={onSubmit} className="flex min-h-0 flex-1 flex-col">
              {body}
            </form>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col">{body}</div>
          )}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

/** A row in a sheet to tick, as Link's plan picker. */
export function LinkPickRow({
  icon,
  title,
  detail,
  checked,
  disabled,
  onChange,
  children,
}: {
  icon: ReactNode;
  title: string;
  detail?: ReactNode;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  children?: ReactNode;
}) {
  return (
    <div
      className={cn(
        "mb-1.5 rounded-md border transition-colors",
        checked
          ? "border-foreground/20 bg-foreground/5"
          : "border-border hover:border-foreground/20 hover:bg-foreground/5",
      )}
    >
      <label className="flex min-h-[52px] cursor-pointer items-center gap-2.5 px-3 py-2">
        {icon}
        <span className="min-w-0 flex-1">
          <strong className="block truncate text-sm font-[550] leading-snug">
            {title}
          </strong>
          {detail ? (
            <small className="block truncate text-xs text-faint">
              {detail}
            </small>
          ) : null}
        </span>
        <input
          type="checkbox"
          checked={checked}
          disabled={disabled}
          aria-label={title}
          onChange={(event) => onChange(event.target.checked)}
          className="peer size-4 shrink-0 cursor-pointer appearance-none rounded border border-foreground/30 transition-colors checked:border-[#c4c4c8] checked:bg-[#c4c4c8] hover:border-foreground/55 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        />
      </label>
      {checked && children ? (
        <div className="border-t border-border px-3 py-2">{children}</div>
      ) : null}
    </div>
  );
}

/** A limit typed in place: `$ 25 / Mo`, or `80 %`; empty for none. */
export function LinkLimitInput({
  dollars,
  value,
  onChange,
  label,
  disabled,
}: {
  dollars: boolean;
  value: string;
  onChange: (value: string) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <span className="inline-flex h-7 w-24 shrink-0 items-center justify-end gap-[3px] rounded-md border border-input bg-background px-2 text-[13px] text-faint transition-colors focus-within:border-brand focus-within:outline focus-within:outline-1 focus-within:outline-brand hover:border-foreground/40">
      {dollars && value !== "" ? <i className="not-italic">$</i> : null}
      <input
        type="text"
        inputMode="decimal"
        value={value}
        placeholder="None"
        aria-label={label}
        disabled={disabled}
        autoComplete="off"
        onChange={(event) => onChange(event.target.value)}
        className="min-w-[2ch] max-w-[8ch] bg-transparent text-right text-[13px] tabular-nums text-foreground [field-sizing:content] placeholder:text-faint focus:outline-none"
      />
      {value !== "" ? (
        <i className="shrink-0 not-italic">{dollars ? "/ Mo" : "%"}</i>
      ) : null}
    </span>
  );
}

export function DeletedBadge() {
  return (
    <span className="rounded-sm border border-destructive/40 px-1.5 py-0.5 text-[11px] font-medium text-destructive">
      Deleted
    </span>
  );
}

export function ActiveBadge() {
  return (
    <span className="rounded-sm border border-brand/40 bg-brand/10 px-1.5 py-0.5 text-[11px] font-medium text-brand">
      Active
    </span>
  );
}

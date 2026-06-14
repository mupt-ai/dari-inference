export function DeletedBadge() {
  return (
    <span className="border border-destructive/40 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-destructive">
      Deleted
    </span>
  );
}

export function ActiveBadge() {
  return (
    <span className="border border-brand/60 bg-brand/10 px-1.5 py-0.5 text-[10px] uppercase tracking-widest text-brand">
      Active
    </span>
  );
}

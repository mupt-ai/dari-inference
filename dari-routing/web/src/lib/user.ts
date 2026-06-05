import type { Session } from "@supabase/supabase-js";

export function displayNameFromSession(session: Session): string | null {
  const metadata = session.user.user_metadata;
  const name = metadata.full_name ?? metadata.name;
  return typeof name === "string" && name.trim() ? name : null;
}

export function personalAccountName(session: Session): string {
  const displayName = displayNameFromSession(session);
  if (displayName) return `${displayName} Personal`;
  const email = session.user.email;
  if (email) return `${email.split("@")[0]} Personal`;
  return "your routing account";
}

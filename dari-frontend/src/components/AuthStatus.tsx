/** A sign-in step under way, or why it failed. */
export function AuthStatus({
  title = "Sign-In Failed",
  message,
  error,
}: {
  title?: string;
  message: string;
  error: string | null;
}) {
  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center px-6">
        <div className="max-w-md rounded-md border border-destructive/50 bg-destructive/10 p-6 text-sm">
          <div className="mb-2 font-medium">{title}</div>
          <div className="text-destructive-foreground">{error}</div>
        </div>
      </div>
    );
  }
  return (
    <div className="flex h-screen items-center justify-center text-muted-foreground">
      {message}
    </div>
  );
}

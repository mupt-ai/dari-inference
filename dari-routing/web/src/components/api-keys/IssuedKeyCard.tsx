import { useState } from "react";
import { Check, Copy, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { copyTextToClipboard } from "@/lib/clipboard";
import type { IssuedRoutingApiKey } from "@/lib/auth";

type Props = {
  issued: IssuedRoutingApiKey;
  onDismiss: () => void;
};

export default function IssuedKeyCard({ issued, onDismiss }: Props) {
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState<string | null>(null);

  const handleCopy = async () => {
    const didCopy = await copyTextToClipboard(issued.api_key);
    if (!didCopy) {
      setCopied(false);
      setCopyError("Copy failed. Select the key and copy it manually.");
      return;
    }
    setCopyError(null);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };

  return (
    <Card className="mb-6 border-brand/60">
      <CardHeader className="flex flex-row items-start justify-between gap-2 space-y-0">
        <div className="flex flex-col gap-1.5">
          <CardTitle>Copy Your Key Now</CardTitle>
          <CardDescription>
            This is the only time the full key will be shown.
          </CardDescription>
        </div>
        <button
          type="button"
          aria-label="Dismiss"
          onClick={onDismiss}
          className="-mr-1 -mt-1 inline-flex h-7 w-7 shrink-0 items-center justify-center text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          <X className="h-4 w-4" />
        </button>
      </CardHeader>
      <CardContent>
        <div className="flex items-stretch gap-2">
          <div
            role="textbox"
            aria-label="New routing API key"
            tabIndex={0}
            className="min-w-0 flex-1 select-all border border-border bg-card px-3 py-2 font-mono text-xs text-foreground outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            <code className="break-all">{issued.api_key}</code>
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleCopy}
            className="h-auto shrink-0"
          >
            {copied ? (
              <>
                <Check className="mr-1.5 h-3 w-3 text-brand" />
                Copied
              </>
            ) : (
              <>
                <Copy className="mr-1.5 h-3 w-3" />
                Copy
              </>
            )}
          </Button>
        </div>
        {copyError ? (
          <p className="mt-2 text-xs text-muted-foreground">{copyError}</p>
        ) : null}
      </CardContent>
    </Card>
  );
}

import { useEffect, useState } from "react";
import { Link, useOutletContext, useParams } from "react-router-dom";

import { Button } from "@/components/ui/button";
import { acceptOrganizationInvitation } from "@/lib/auth";
import { errorMessage } from "@/lib/utils";
import type { AppContext } from "@/routes/AppLayout";

export default function AcceptInvitation() {
  const { invitationId } = useParams();
  const { onInvitationAccepted } = useOutletContext<AppContext>();
  const [status, setStatus] = useState<"loading" | "accepted" | "error">(
    "loading"
  );
  const [message, setMessage] = useState("Accepting invitation…");

  useEffect(() => {
    let cancelled = false;
    if (!invitationId) {
      setStatus("error");
      setMessage("Invitation link is missing an invitation id.");
      return;
    }
    acceptOrganizationInvitation(invitationId)
      .then(async (organization) => {
        if (cancelled) return;
        await onInvitationAccepted(organization);
        if (cancelled) return;
        setStatus("accepted");
        setMessage(`You joined ${organization.name}.`);
      })
      .catch((error) => {
        if (cancelled) return;
        setStatus("error");
        setMessage(errorMessage(error));
      });
    return () => {
      cancelled = true;
    };
  }, [invitationId, onInvitationAccepted]);

  return (
    <div className="mx-auto flex min-h-[60vh] max-w-lg flex-col items-center justify-center px-6 text-center">
      <div className="w-full border border-border bg-card p-8">
        <h1 className="text-2xl font-medium">
          {status === "accepted" ? "Invitation Accepted" : "Organization Invitation"}
        </h1>
        <p className="mt-4 text-sm text-muted-foreground">{message}</p>
        {status === "accepted" ? (
          <Button asChild className="mt-6">
            <Link to="/routers">Continue</Link>
          </Button>
        ) : null}
        {status === "error" ? (
          <Button asChild variant="outline" className="mt-6">
            <Link to="/settings">Back To Settings</Link>
          </Button>
        ) : null}
      </div>
    </div>
  );
}

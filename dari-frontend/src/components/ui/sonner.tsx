import type { CSSProperties } from "react";
import {
  CircleAlert,
  CircleCheck,
  Info,
  LoaderCircle,
  TriangleAlert,
  X,
} from "lucide-react";
import { Toaster as Sonner, type ToasterProps } from "sonner";

const toasterStyle = {
  "--width": "24rem",
  fontFamily: "inherit",
  zIndex: 40,
  transitionDuration: "200ms",
} as CSSProperties;

export function Toaster(props: ToasterProps) {
  return (
    <Sonner
      theme="dark"
      position="bottom-right"
      offset={{
        right: "calc(2rem + env(safe-area-inset-right))",
        bottom: "max(1rem, env(safe-area-inset-bottom))",
      }}
      mobileOffset={{
        right: "max(1rem, env(safe-area-inset-right))",
        bottom: "max(1rem, env(safe-area-inset-bottom))",
        left: "max(1rem, env(safe-area-inset-left))",
      }}
      icons={{
        success: <CircleCheck className="size-5 text-foreground" />,
        info: <Info className="size-5 text-foreground" />,
        warning: <TriangleAlert className="size-5 text-warning" />,
        error: <CircleAlert className="size-5 text-destructive" />,
        loading: (
          <LoaderCircle className="size-5 motion-safe:animate-spin" />
        ),
        close: <X className="size-4" />,
      }}
      containerAriaLabel="Notifications"
      toastOptions={{
        unstyled: true,
        style: { transitionDuration: "200ms" },
        closeButtonAriaLabel: "Dismiss Notification",
        classNames: {
          toast:
            "relative flex w-full items-start gap-3 rounded-lg border border-border bg-popover p-4 pr-14 text-popover-foreground shadow-lg shadow-black/40 [&>*]:!duration-150",
          error: "border-destructive/50",
          content: "min-w-0 flex-1",
          title:
            "text-pretty text-sm font-medium leading-5 !text-foreground",
          description:
            "mt-1 break-words text-pretty text-sm leading-5 !text-muted-foreground",
          icon: "mt-0.5 flex size-5 shrink-0 items-center justify-center",
          closeButton:
            "absolute right-1 top-1 flex size-11 items-center justify-center rounded-md border !border-transparent !bg-transparent !text-muted-foreground transition-colors hover:!bg-accent hover:!text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        },
      }}
      style={toasterStyle}
      {...props}
    />
  );
}

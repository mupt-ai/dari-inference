import {
  useEffect,
  useRef,
  useState,
  type AnchorHTMLAttributes,
  type ReactNode,
} from "react";

const buttonVariantClasses = {
  primary: "bg-foreground text-background hover:bg-foreground/90",
  // As the home page's outline buttons: a soft gray edge that brightens to white, the text staying white.
  outline: "border border-foreground/[.28] text-foreground hover:border-foreground",
} as const;

type LinkButtonProps = Omit<
  AnchorHTMLAttributes<HTMLAnchorElement>,
  "className"
> & {
  children: ReactNode;
  variant?: keyof typeof buttonVariantClasses;
  compact?: boolean;
  fullWidth?: boolean;
};

export function LinkButton({
  children,
  variant = "outline",
  compact = false,
  fullWidth = false,
  ...anchorProps
}: LinkButtonProps) {
  return (
    <a
      {...anchorProps}
      className={[
        "inline-flex items-center justify-center whitespace-nowrap text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand",
        compact ? "h-9 px-4" : "h-11 px-5",
        fullWidth ? "w-full" : "",
        buttonVariantClasses[variant],
      ].join(" ")}
    >
      {children}
    </a>
  );
}

export function Reveal({
  children,
  delay = 0,
  className = "",
}: {
  children: ReactNode;
  delay?: number;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node) {
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { threshold: 0 }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return (
    <div
      ref={ref}
      className={["reveal", visible ? "is-visible" : "", className].join(" ")}
      style={delay ? { transitionDelay: `${delay}ms` } : undefined}
    >
      {children}
    </div>
  );
}

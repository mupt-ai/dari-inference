import {
  useEffect,
  useRef,
  useState,
  type AnchorHTMLAttributes,
  type ReactNode,
} from "react";

const buttonVariantClasses = {
  primary: "bg-foreground text-background hover:bg-foreground/90",
  outline:
    "border border-border text-foreground hover:border-brand-dark hover:text-brand",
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

export function SectionHeading({
  kicker,
  children,
}: {
  kicker?: string;
  children: ReactNode;
}) {
  return (
    <div>
      {kicker ? (
        <p className="text-xs uppercase tracking-widest text-brand">{kicker}</p>
      ) : null}
      <h2
        className={[
          kicker ? "mt-3" : "",
          "text-2xl font-medium tracking-tight sm:text-3xl",
        ].join(" ")}
      >
        {children}
      </h2>
    </div>
  );
}

export function SectionMarks() {
  return (
    <span
      aria-hidden="true"
      className="pointer-events-none absolute inset-x-0 top-0 hidden select-none min-[1200px]:block"
    >
      <span className="absolute left-0 top-0 -translate-x-1/2 -translate-y-1/2 text-sm leading-none text-muted-foreground/50">
        +
      </span>
      <span className="absolute right-0 top-0 -translate-y-1/2 translate-x-1/2 text-sm leading-none text-muted-foreground/50">
        +
      </span>
    </span>
  );
}

import { COUNTRIES } from "@/lib/phone";
import { cn } from "@/lib/utils";

const names = new Intl.DisplayNames(["en"], { type: "region" });
const flag = (iso: string) =>
  String.fromCodePoint(...[...iso].map((c) => 0x1f1a5 + c.charCodeAt(0)));

export function PhoneInput({
  country,
  onCountryChange,
  value,
  onChange,
  disabled,
  autoFocus,
  className,
}: {
  country: string;
  onCountryChange: (iso: string) => void;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  autoFocus?: boolean;
  className?: string;
}) {
  const dial = COUNTRIES.find(([iso]) => iso === country)?.[1] ?? "1";
  return (
    <div
      className={cn(
        "flex h-9 w-full overflow-hidden rounded-md border border-input bg-background text-base transition-colors focus-within:border-ring focus-within:ring-1 focus-within:ring-ring md:text-sm",
        disabled && "opacity-50",
        className
      )}
    >
      <div className="relative flex shrink-0 items-center gap-1 border-r border-input pl-3 pr-2">
        <span aria-hidden="true">{flag(country)}</span>
        <span className="text-muted-foreground">+{dial}</span>
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" className="text-faint">
          <path d="M2 4l3 3 3-3" fill="none" stroke="currentColor" strokeWidth="1.5" />
        </svg>
        <select
          aria-label="Country"
          value={country}
          onChange={(event) => onCountryChange(event.target.value)}
          disabled={disabled}
          className="absolute inset-0 cursor-pointer opacity-0"
        >
          {COUNTRIES.map(([iso, code]) => (
            <option key={iso} value={iso}>
              {flag(iso)} {names.of(iso)} (+{code})
            </option>
          ))}
        </select>
      </div>
      <input
        aria-label="Phone Number"
        type="tel"
        autoComplete="tel-national"
        placeholder="Phone number"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        disabled={disabled}
        autoFocus={autoFocus}
        className="min-w-0 flex-1 bg-transparent px-3 placeholder:text-faint focus:outline-none disabled:cursor-not-allowed"
      />
    </div>
  );
}

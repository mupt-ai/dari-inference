/** Phone numbers: the country list and E.164 normalisation, shared by sign-in and Settings. */

// [ISO code, dial code]. Common countries first-class; anything else can be typed with a leading +.
export const COUNTRIES: [string, string][] = [
  ["US", "1"], ["CA", "1"], ["GB", "44"], ["IN", "91"], ["AU", "61"], ["DE", "49"],
  ["FR", "33"], ["ES", "34"], ["IT", "39"], ["NL", "31"], ["BE", "32"], ["CH", "41"],
  ["AT", "43"], ["SE", "46"], ["NO", "47"], ["DK", "45"], ["FI", "358"], ["IE", "353"],
  ["PT", "351"], ["PL", "48"], ["CZ", "420"], ["GR", "30"], ["TR", "90"], ["IL", "972"],
  ["AE", "971"], ["SA", "966"], ["EG", "20"], ["NG", "234"], ["KE", "254"], ["ZA", "27"],
  ["BR", "55"], ["MX", "52"], ["AR", "54"], ["CL", "56"], ["CO", "57"], ["PE", "51"],
  ["JP", "81"], ["KR", "82"], ["CN", "86"], ["HK", "852"], ["TW", "886"], ["SG", "65"],
  ["MY", "60"], ["TH", "66"], ["VN", "84"], ["PH", "63"], ["ID", "62"], ["PK", "92"],
  ["BD", "880"], ["LK", "94"], ["NZ", "64"], ["UA", "380"], ["RO", "40"], ["HU", "36"],
];

/** The visitor's country from their browser locale, falling back to the US. */
export function defaultCountry(): string {
  const region = new Intl.Locale(navigator.language).maximize().region;
  return COUNTRIES.some(([iso]) => iso === region) ? region! : "US";
}

/**
 * `US` + `(555) 123-4567` → `+15551234567`. A number typed or pasted with its own
 * `+` or `00` prefix wins; a trunk 0 is dropped, and a US/CA number that already
 * starts with its 1 is not prefixed twice. Null unless E.164.
 */
export function toE164(country: string, input: string): string | null {
  let digits = input.replace(/[\s().-]/g, "").replace(/^00/, "+");
  const dial = COUNTRIES.find(([iso]) => iso === country)?.[1] ?? "1";
  if (!digits.startsWith("+")) {
    digits = digits.replace(/^0+/, "");
    if (dial === "1" && /^1\d{10}$/.test(digits)) digits = digits.slice(1);
    digits = `+${dial}${digits}`;
  }
  return /^\+[1-9]\d{6,14}$/.test(digits) ? digits : null;
}

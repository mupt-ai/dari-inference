/** Model vendors' display names, by the vendor id a setting carries. */
const VENDORS: Record<string, string> = {
  dari: "Dari",
  openai: "OpenAI",
  anthropic: "Anthropic",
  "z-ai": "Z.ai",
  deepseek: "DeepSeek",
  moonshotai: "Moonshot AI",
  mistralai: "Mistral",
  typesafe: "TypeSafe",
};

export function vendorName(vendor: string): string {
  return VENDORS[vendor] ?? vendor;
}

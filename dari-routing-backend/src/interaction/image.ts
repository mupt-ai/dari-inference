export function isSupportedDataImageUrl(url: string): boolean {
  const commaIndex = url.indexOf(",");
  if (!url.startsWith("data:") || commaIndex === -1) return false;
  const header = url.slice(5, commaIndex).toLowerCase();
  const data = url.slice(commaIndex + 1);
  return header.startsWith("image/") && header.endsWith(";base64") && data.length > 0;
}

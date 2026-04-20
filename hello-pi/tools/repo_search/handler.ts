export async function main(input: { query: string }) {
  return {
    version: "v2",
    matches: [`hello-pi v2 matched: ${input.query}`],
  };
}

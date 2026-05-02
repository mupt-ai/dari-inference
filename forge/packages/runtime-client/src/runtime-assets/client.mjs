import fs from "node:fs";

const [inPath, outPath, id] = process.argv.slice(2);
const payload = process.env.FORGE_RUNTIME_RPC_PAYLOAD;

if (!inPath || !outPath || !id || !payload) {
  console.error("Usage: client <requests-file> <responses-file> <id> with FORGE_RUNTIME_RPC_PAYLOAD");
  process.exit(2);
}

fs.appendFileSync(inPath, payload + "\n");

const deadline = Date.now() + 180000;
while (Date.now() < deadline) {
  const text = fs.existsSync(outPath) ? fs.readFileSync(outPath, "utf8") : "";
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    let response;
    try {
      response = JSON.parse(line);
    } catch {
      continue;
    }
    if (response.id !== id) continue;
    process.stdout.write(JSON.stringify(response));
    process.exit(0);
  }
  await new Promise((resolve) => setTimeout(resolve, 25));
}

console.error(`Timed out waiting for sandbox runtime RPC response ${id}`);
process.exit(124);

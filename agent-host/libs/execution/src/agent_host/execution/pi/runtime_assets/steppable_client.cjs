const fs = require('node:fs');
const [,, inPath, outPath, id] = process.argv;
const payload = fs.readFileSync(0, 'utf8').trim() + '\n';
fs.appendFileSync(inPath, payload);
const start = Date.now();
let offset = 0;
while (Date.now() - start < 30 * 60 * 1000) {
  if (fs.existsSync(outPath)) {
    const text = fs.readFileSync(outPath, 'utf8');
    const chunk = text.slice(offset);
    offset = text.length;
    for (const line of chunk.split('\n')) {
      if (!line.trim()) continue;
      try {
        const msg = JSON.parse(line);
        if (msg.id === id) { process.stdout.write(JSON.stringify(msg)); process.exit(0); }
      } catch {}
    }
  }
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 100);
}
console.error(`Timed out waiting for PI steppable response ${id}`);
process.exit(124);

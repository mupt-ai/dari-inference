const fs = require('node:fs');
const [,, inPath, outPath, id] = process.argv;
const payload = fs.readFileSync(0, 'utf8').trim() + '\n';
fs.appendFileSync(inPath, payload);
const start = Date.now();
let offset = 0;
let buffered = '';
function writeAndExit(text) {
  fs.writeSync(1, text);
  process.exit(0);
}
while (Date.now() - start < 30 * 60 * 1000) {
  if (fs.existsSync(outPath)) {
    const text = fs.readFileSync(outPath, 'utf8');
    const chunk = text.slice(offset);
    offset = text.length;
    buffered += chunk;
    const lines = buffered.split('\n');
    buffered = lines.pop() || '';
    for (const line of lines) {
      if (!line.trim()) continue;
      try {
        const msg = JSON.parse(line);
        if (msg.id === id) writeAndExit(JSON.stringify(msg));
      } catch {}
    }
    if (buffered.trim()) {
      try {
        const msg = JSON.parse(buffered);
        if (msg.id === id) writeAndExit(JSON.stringify(msg));
      } catch {}
    }
  }
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 100);
}
console.error(`Timed out waiting for PI steppable response ${id}`);
process.exit(124);

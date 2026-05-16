const http = require('node:http');
const { spawn } = require('node:child_process');

const [, , portArg, serverPath] = process.argv;
const port = Number(portArg || process.env.DARI_PI_RPC_PORT || '8765');
const token = process.env.DARI_PI_RPC_TOKEN || '';

const child = spawn(process.execPath, [serverPath], {
  env: process.env,
  stdio: ['pipe', 'pipe', 'pipe'],
});

const pending = new Map();
let stdoutBuffer = '';
let stderrBuffer = '';
let childExit = null;

child.stdout.setEncoding('utf8');
child.stdout.on('data', (chunk) => {
  stdoutBuffer += chunk;
  const lines = stdoutBuffer.split('\n');
  stdoutBuffer = lines.pop() || '';
  for (const line of lines) handleLine(line);
});

child.stderr.setEncoding('utf8');
child.stderr.on('data', (chunk) => {
  stderrBuffer = (stderrBuffer + chunk).slice(-8000);
  process.stderr.write(chunk);
});

child.on('exit', (code, signal) => {
  childExit = { code, signal };
  for (const [id, entry] of pending) {
    clearTimeout(entry.timeout);
    entry.reject(new Error(`Pi steppable child exited before response ${id}: code=${code} signal=${signal}; ${stderrBuffer}`));
  }
  pending.clear();
});

function handleLine(line) {
  if (!line.trim()) return;
  let msg;
  try {
    msg = JSON.parse(line);
  } catch (error) {
    process.stderr.write(`Ignoring non-JSON Pi steppable output: ${line}\n`);
    return;
  }
  const id = msg && msg.id;
  const entry = pending.get(id);
  if (!entry) return;
  pending.delete(id);
  clearTimeout(entry.timeout);
  entry.resolve(msg);
}

function sendToChild(payload) {
  if (childExit) {
    return Promise.reject(new Error(`Pi steppable child is not running: code=${childExit.code} signal=${childExit.signal}; ${stderrBuffer}`));
  }
  if (!payload || typeof payload !== 'object' || typeof payload.id !== 'string') {
    return Promise.reject(new Error('Pi steppable HTTP request must include string id'));
  }
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      pending.delete(payload.id);
      reject(new Error(`Timed out waiting for Pi steppable response ${payload.id}`));
    }, 30 * 60 * 1000);
    pending.set(payload.id, { resolve, reject, timeout });
    child.stdin.write(`${JSON.stringify(payload)}\n`, (error) => {
      if (error) {
        pending.delete(payload.id);
        clearTimeout(timeout);
        reject(error);
      }
    });
  });
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    let body = '';
    req.setEncoding('utf8');
    req.on('data', (chunk) => {
      body += chunk;
      if (body.length > 20 * 1024 * 1024) {
        reject(new Error('Pi steppable HTTP request too large'));
        req.destroy();
      }
    });
    req.on('end', () => {
      try {
        resolve(JSON.parse(body || '{}'));
      } catch (error) {
        reject(error);
      }
    });
    req.on('error', reject);
  });
}

function writeJson(res, status, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    'content-type': 'application/json',
    'content-length': Buffer.byteLength(body),
  });
  res.end(body);
}

function authorized(req) {
  if (!token) return true;
  return req.headers.authorization === `Bearer ${token}`;
}

const server = http.createServer(async (req, res) => {
  try {
    if (req.method === 'GET' && req.url === '/health') {
      writeJson(res, childExit ? 503 : 200, { ok: !childExit, childExit });
      return;
    }
    if (req.method !== 'POST' || req.url !== '/rpc') {
      writeJson(res, 404, { error: 'not found' });
      return;
    }
    if (!authorized(req)) {
      writeJson(res, 401, { error: 'unauthorized' });
      return;
    }
    const payload = await readJson(req);
    const response = await sendToChild(payload);
    writeJson(res, 200, response);
  } catch (error) {
    writeJson(res, 500, { success: false, error: error && error.stack ? error.stack : String(error) });
  }
});

server.listen(port, '0.0.0.0', () => {
  process.stderr.write(`Pi steppable HTTP RPC listening on ${port}\n`);
});

process.on('SIGTERM', () => {
  child.kill('SIGTERM');
  server.close(() => process.exit(0));
});

# Deploy

Build a Forge bundle:

```bash
forge build
```

The build output is open and lives in `.forge/build/`:

```txt
manifest.json
agent.mjs
snapshot/
```

Deploy to managed infrastructure:

```bash
FORGE_API_URL=https://api.example.com forge deploy --target managed
```

Deploy to a compatible self-hosted backend:

```bash
forge deploy --target self-hosted --url https://forge.example.com
```

# Pi extensions

Forge supports Pi extensions by snapshotting extension files and passing extension paths to the steppable Pi runtime.

```ts
const agent = await init({
  extensions: ["./.pi/extensions/hello.ts"],
});
```

Include extension files in `forge.yml`:

```yaml
include:
  - .pi/extensions/**
```

The `examples/pi-extension` project includes Pi's real minimal `hello.ts` extension, which registers a custom `hello` tool via `pi.registerTool()`.

MVP support is focused on extension-registered tools, lifecycle/event hooks needed for headless execution, context hooks, and provider hooks supported by the underlying Pi runtime.

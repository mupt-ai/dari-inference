# Support agent

A practical Forge agent that answers customer questions from a local knowledge base.

It demonstrates:

- `init()` with a local sandbox, cwd, model, instructions, and a custom tool
- `session.task()` for isolated research that does not pollute the customer thread
- `session.skill()` loading real Markdown instructions from `.agents/skills/answer-support/SKILL.md`
- bundled runtime context via `forge.yml` includes

```bash
node packages/cli/dist/index.js build --cwd examples/support-agent
```

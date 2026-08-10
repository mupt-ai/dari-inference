# Dari Skill

The Dari skill gives AI coding tools a focused workflow for creating and configuring Dari managed routers. It covers CLI installation, authentication, YAML manifests, provider keys, evals, and routed requests.

Full documentation: <https://docs.dari.dev>.

This repository is an editor-tool skill for the managed router. It does not configure the self-hosted [Dari Router Framework](https://github.com/mupt-ai/dari-router-core).

## Install

### Claude Code

```text
/plugin marketplace add mupt-ai/dari-skill
/plugin install dari@mupt-ai-dari-skill
```

Or copy the skill directly:

```bash
git clone https://github.com/mupt-ai/dari-skill.git
cp -r dari-skill/skills/dari ~/.claude/skills/
```

### Codex

```text
codex plugin marketplace add mupt-ai/dari-skill
```

Or download the skill file:

```bash
mkdir -p ~/.agents/skills/dari
curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-skill/main/skills/dari/SKILL.md \
  -o ~/.agents/skills/dari/SKILL.md
```

Restart the coding tool after a direct install. Ask it to create or configure a Dari router to use the skill.

## Contents

- [`skills/dari/SKILL.md`](skills/dari/SKILL.md) — the managed-router workflow.
- [Claude Code plugin manifest](.claude-plugin/plugin.json)
- [Codex plugin manifest](.codex-plugin/plugin.json)

Other coding tools can use the skill body if they support plain Markdown instructions. Copy `skills/dari/SKILL.md` into the tool's instruction directory.

## Issues

Report skill issues in [this repository](https://github.com/mupt-ai/dari-skill/issues). Report CLI issues in the [Dari CLI repository](https://github.com/mupt-ai/dari-cli/issues).

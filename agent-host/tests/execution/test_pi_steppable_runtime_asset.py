from __future__ import annotations

import json
import shutil
import subprocess
from importlib import resources

import pytest


def test_steppable_server_formats_managed_skills_in_system_prompt() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to exercise the steppable runtime asset")

    asset_path = resources.files("agent_host.execution.pi").joinpath(
        "runtime_assets/steppable_server.cjs"
    )
    script = f"""
const server = require({json.dumps(str(asset_path))});
const prompt = server.buildManagedSystemPrompt(null, {{
  systemPrompt: 'Base prompt.',
  agentsMd: '# Project notes',
  managedSkills: [
    {{
      name: 'review',
      description: 'Review code changes.',
      location: '.dari/agent-resources/source-bundle/skills/review/SKILL.md',
      base_dir: '.dari/agent-resources/source-bundle/skills/review',
      disable_model_invocation: false,
    }},
    {{
      name: 'hidden',
      description: 'Hidden skill.',
      location: '.dari/agent-resources/source-bundle/skills/hidden/SKILL.md',
      base_dir: '.dari/agent-resources/source-bundle/skills/hidden',
      disable_model_invocation: true,
    }},
  ],
}});
if (!prompt.includes("Base prompt.\\n\\n# Project notes")) throw new Error(prompt);
if (!prompt.includes('<available_skills>')) throw new Error(prompt);
if (!prompt.includes('<name>review</name>')) throw new Error(prompt);
if (!prompt.includes('<description>Review code changes.</description>')) throw new Error(prompt);
if (!prompt.includes('<location>.dari/agent-resources/source-bundle/skills/review/SKILL.md</location>')) throw new Error(prompt);
if (!prompt.includes('pass them to the read tool exactly as shown')) throw new Error(prompt);
if (prompt.includes('<name>hidden</name>')) throw new Error(prompt);
"""

    subprocess.run([node, "-e", script], check=True)

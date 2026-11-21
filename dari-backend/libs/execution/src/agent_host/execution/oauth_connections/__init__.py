"""Provider subscription OAuth connections."""

from .anthropic import AnthropicClaudeCodeOAuthConnection
from .github import GitHubCopilotOAuthConnection
from .meta import MetaMuseOAuthConnection
from .openai import OpenAIOAuthConnection
from .opencode import OpenCodeGoConnection
from .vercel import VercelTokenPassConnection
from .xai import XaiGrokOAuthConnection

__all__ = [
    "AnthropicClaudeCodeOAuthConnection",
    "GitHubCopilotOAuthConnection",
    "MetaMuseOAuthConnection",
    "OpenAIOAuthConnection",
    "OpenCodeGoConnection",
    "VercelTokenPassConnection",
    "XaiGrokOAuthConnection",
]

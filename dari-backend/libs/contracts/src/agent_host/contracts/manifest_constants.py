"""Manifest validation constants shared by contract parsers."""

from .harnesses import SUPPORTED_HARNESS_KINDS as _SUPPORTED_HARNESS_KINDS

SUPPORTED_HARNESS_KINDS = _SUPPORTED_HARNESS_KINDS
SUPPORTED_HARNESS_PROTOCOLS = ("dari-runtime-v1",)
HARNESS_FIELDS = {"kind", "protocol", "flue"}
CUSTOM_RUNTIME_SERVER_FIELDS = {"command", "port", "health_path", "advance_path"}
FLUE_HARNESS_FIELDS = {"agent", "build_command"}
SUPPORTED_TOOL_RUNTIMES = ("typescript", "python")

ROOT_FIELDS = {
    "name",
    "harness",
    "instructions",
    "sandbox",
    "llm",
    "model_backend",
    "built_in_tools",
    "custom_tools",
    "skills",
    "extensions",
}
INSTRUCTIONS_FIELDS = {"system"}
SANDBOX_FIELDS = {
    "provider",
    "provider_api_key_secret",
    "dockerfile",
    "env",
    "secrets",
    "resources",
    "runtimes",
    "packages",
    "setup",
    "internet_access",
    "storage_mount_path",
    "storage_binding",
}
SANDBOX_RESOURCES_FIELDS = {"cpu", "memory_mb"}
SANDBOX_RUNTIMES_FIELDS = {"node", "python", "go"}
SANDBOX_PACKAGES_FIELDS = {"apt"}
SANDBOX_SETUP_FIELDS = {"script"}
LLM_OPTION_FIELDS = {"provider", "model", "base_url", "api_key_secret", "retry_policy"}
LLM_FIELDS = LLM_OPTION_FIELDS | {"default", "options"}
SUPPORTED_LLM_PROVIDERS = ("fireworks", "openai", "anthropic")
RETRY_POLICY_FIELDS = {
    "maximum_attempts",
    "initial_interval_seconds",
    "backoff_coefficient",
    "maximum_interval_seconds",
}
LLM_RETRY_POLICY_FIELDS = RETRY_POLICY_FIELDS
BUILT_IN_TOOL_FIELDS = {"name", "execution_mode"}
CUSTOM_TOOL_FIELDS = {
    "name",
    "source_name",
    "source_path",
    "description",
    "input_schema",
    "input_schema_json",
    "output_schema",
    "output_schema_json",
    "runtime",
    "handler",
    "retries",
    "retry_policy",
    "timeout_seconds",
    "execution_mode",
}
SKILL_FIELDS = {
    "name",
    "source_path",
    "skill_file",
    "description",
    "disable_model_invocation",
}
EXTENSION_FIELDS = {"name", "source_path"}
EXECUTION_MODES = ("external", "main")
BUILT_IN_EXECUTION_MODES = ("main",)
SUPPORTED_BUILT_IN_TOOL_NAMES = ("read", "bash", "edit", "write", "grep", "find", "ls")

DEFAULT_LLM_BASE_URL = "https://api.fireworks.ai/inference/v1"
DEFAULT_LLM_RETRY_POLICY_MAXIMUM_ATTEMPTS = 3
DEFAULT_LLM_RETRY_POLICY_INITIAL_INTERVAL_SECONDS = 1
DEFAULT_LLM_RETRY_POLICY_BACKOFF_COEFFICIENT = 2.0
DEFAULT_LLM_RETRY_POLICY_MAXIMUM_INTERVAL_SECONDS = 30
MAX_LLM_RETRY_POLICY_MAXIMUM_ATTEMPTS = 10
MAX_LLM_RETRY_POLICY_INTERVAL_SECONDS = 300
MAX_LLM_RETRY_POLICY_BACKOFF_COEFFICIENT = 10.0

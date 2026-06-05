"""Prepare managed skill payloads from a pinned source bundle."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from agent_host.contracts import AgentManifest, RuntimeManagedSkill

from .source_bundle_paths import MANAGED_SOURCE_BUNDLE_ROOT
from .storage.source_snapshots import extract_source_snapshot_archive


def build_managed_skills(
    *,
    source_archive_bytes: bytes,
    manifest: AgentManifest,
) -> tuple[RuntimeManagedSkill, ...]:
    """Return the Pi bootstrap payload for manifest-declared managed skills."""
    if not manifest.skills:
        return ()

    with TemporaryDirectory(prefix="agent-host-managed-skills-") as temp_dir:
        temp_root = Path(temp_dir)
        source_archive_path = temp_root / "source-bundle.tar.gz"
        source_archive_path.write_bytes(source_archive_bytes)
        extracted_root = temp_root / "source-bundle"
        extract_source_snapshot_archive(source_archive_path, extracted_root)

        registrations: list[RuntimeManagedSkill] = []
        for skill in manifest.skills:
            skill_file_path = extracted_root / skill.skill_file
            if not skill_file_path.is_file():
                raise RuntimeError(
                    "Managed skill "
                    f"{skill.name!r} skill file {skill.skill_file!r} "
                    "was missing from the pinned bundle."
                )
            try:
                raw_text = skill_file_path.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                raise RuntimeError(
                    "Managed skill "
                    f"{skill.name!r} skill file {skill.skill_file!r} "
                    "must be valid UTF-8 text."
                ) from exc

            source_path = PurePosixPath(skill.source_path)
            skill_file = PurePosixPath(skill.skill_file)
            registrations.append(
                RuntimeManagedSkill(
                    name=skill.name,
                    description=skill.description,
                    location=str(MANAGED_SOURCE_BUNDLE_ROOT / skill_file),
                    base_dir=str(MANAGED_SOURCE_BUNDLE_ROOT / source_path),
                    content=_strip_markdown_frontmatter(raw_text),
                    disable_model_invocation=skill.disable_model_invocation is True,
                )
            )
        return tuple(registrations)


def _strip_markdown_frontmatter(raw_text: str) -> str:
    if not raw_text.startswith("---\n"):
        return raw_text.strip()
    _, _, remainder = raw_text.partition("---\n")
    _, separator, body = remainder.partition("\n---\n")
    if separator != "\n---\n":
        return raw_text.strip()
    return body.strip()

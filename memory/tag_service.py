from __future__ import annotations

from infrstructure.config import MemoryConfig
from memory.models import SubTagProposal
from memory.repository import MemoryRepository


class MemoryTagService:
    """Govern top-level and sub-tag creation/validation rules."""

    def __init__(self, repository: MemoryRepository, config: MemoryConfig):
        self.repository = repository
        self.config = config

    def list_top_tags(self):
        return self.repository.list_top_tags()

    def list_sub_tags(self, top_tag: str):
        return self.repository.list_sub_tags(top_tag)

    def top_tag_names(self) -> set[str]:
        return {tag.name for tag in self.repository.list_top_tags()}

    def validate_top_tag(self, top_tag: str) -> str:
        existing = self.top_tag_names()
        if top_tag in existing:
            return top_tag
        if not self.config.allow_top_tag_creation:
            raise ValueError(f"Unknown top_tag: {top_tag}")
        if len(existing) >= self.config.max_top_tags:
            raise ValueError("top_tag limit exceeded")
        self.repository.add_top_tag(top_tag, "")
        return top_tag

    def ensure_sub_tags(self, top_tag: str, sub_tags: list[str | SubTagProposal]) -> list[str]:
        if not sub_tags:
            return []
        existing = {tag.name for tag in self.repository.list_sub_tags(top_tag)}
        normalized: list[str] = []
        for sub_tag in sub_tags:
            if isinstance(sub_tag, SubTagProposal):
                name = sub_tag.name.strip()
                description = sub_tag.description
                wants_new = sub_tag.is_new
            else:
                name = str(sub_tag).strip()
                description = ""
                wants_new = name not in existing
            if not name:
                continue
            normalized.append(name)
            if name in existing:
                continue
            if not self.config.allow_sub_tag_creation:
                raise ValueError(f"Unknown sub_tag: {name}")
            if not wants_new:
                raise ValueError(f"Unknown sub_tag (not flagged as new): {name}")
            if len(existing) >= self.config.max_sub_tags_per_top_tag:
                raise ValueError(f"sub_tag limit exceeded for top_tag: {top_tag}")
            description = (description or "")[: self.config.max_tag_description_length]
            self.repository.add_sub_tag(name, top_tag, description)
            existing.add(name)
        return normalized

    def default_top_tag(self) -> str:
        tags = self.repository.list_top_tags()
        if not tags:
            raise ValueError("No top_tag configured")
        return tags[0].name


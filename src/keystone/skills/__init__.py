"""Skills: how a person wants some work done, written once in their own words and followed by their agents when it
fits. An agent's own `skills:` are folders the project gives it; these are the person's."""

from keystone.skills.book import SkillError, Skills
from keystone.skills.config import SkillsConfig
from keystone.skills.writing import Draft

__all__ = ["Draft", "SkillError", "Skills", "SkillsConfig"]

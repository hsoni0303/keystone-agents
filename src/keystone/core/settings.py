"""Settings: process settings from the environment, and the values in `keystone.yaml` that point at the
environment or a secrets folder.

Priority, highest first: environment variables, the `.env` file, then `keystone.yaml`. Process settings use the
`KEYSTONE_` prefix (`KEYSTONE_LOG_LEVEL=debug`). Any key of `keystone.yaml` can be overridden with a double
underscore path after `KEYSTONE__` (`KEYSTONE__SERVER__PORT=9000` sets `server.port`).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import yaml
from pydantic import BaseModel, BeforeValidator, Field, SecretStr, ValidatorFunctionWrapHandler, WrapValidator
from pydantic_settings import BaseSettings, SettingsConfigDict

from keystone.core.errors import ConfigError, Problem

M = TypeVar("M", bound=BaseModel)
OVERRIDE_PREFIX = "KEYSTONE__"


class RuntimeSettings(BaseSettings):
    """Process-level settings, read from `KEYSTONE_*` variables and `.env`."""

    model_config = SettingsConfigDict(env_prefix="KEYSTONE_", env_file=".env", extra="ignore")

    project: Path = Field(default=Path("keystone.yaml"), description="the project file")
    secrets_dir: Path | None = Field(default=None, description=(
        "folder that `secret:name` values are read from (default: `secrets`)"))
    log_level: Literal["debug", "info", "warning", "error"] = Field(default="info", description=(
        "how much the server writes to its log"))


def read_dotenv(path: Path) -> dict[str, str]:
    """`NAME=value` lines of a `.env` file (comments and blank lines skipped, quotes removed)."""
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[name.strip().removeprefix("export ").strip()] = value
    return out


def environment(dotenv: Path | None = None) -> dict[str, str]:
    """The environment as keystone sees it: `.env` values under the real environment's."""
    return {**(read_dotenv(dotenv) if dotenv else {}), **os.environ}


def overrides(env: Mapping[str, str]) -> dict[str, Any]:
    """Config overrides from `KEYSTONE__A__B=value` variables, as a nested dict. Values are read as YAML scalars,
    so `true`, `3` and `0.5` keep their types."""
    out: dict[str, Any] = {}
    for name, raw in env.items():
        if not name.startswith(OVERRIDE_PREFIX):
            continue
        path = [p.lower() for p in name[len(OVERRIDE_PREFIX) :].split("__") if p]
        if not path:
            continue
        try:
            value = yaml.safe_load(raw)
        except yaml.YAMLError:
            value = raw
        node = out
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = value
    return out


def deep_merge(base: Any, over: Any) -> Any:
    """`over` merged into `base`: mappings key by key, anything else replaced."""
    if isinstance(base, dict) and isinstance(over, dict):
        merged = dict(base)
        for key, value in over.items():
            merged[key] = deep_merge(base.get(key), value) if key in base else value
        return merged
    return over


def as_settings(model: type[M], given: M | Mapping[str, Any] | None) -> M:
    """Settings given as they are, as a mapping, or not at all."""
    return given if isinstance(given, model) else model.model_validate(dict(given or {}))


Off = BeforeValidator(lambda value: "off" if value is False else value)
"""For a setting that may be the word `off`, which YAML reads as false when it stands without quotes."""


class Given(str):
    """A value from the environment or a secret. `source` is what the settings say in its place: written down or shown,
    an agent has that and not the value."""

    source: str

    @classmethod
    def of(cls, source: str, value: str) -> Given:
        made = cls(value)
        made.source = source
        return made


def _secret(value: Any, made: ValidatorFunctionWrapHandler) -> SecretStr:
    return SecretStr(value) if isinstance(value, Given) else made(value)


Secret = Annotated[SecretStr, WrapValidator(_secret)]
"""A secret of an agent's settings that still knows where it came from, so the agent can be written down without it."""


def given(source: str, root: Path | None = None) -> Any:
    """What `env:NAME` or `secret:name` stands for now, in the project at `root`."""
    problems: list[tuple[tuple[str | int, ...], Problem]] = []
    value = resolve_values(source, environment(root / ".env" if root else None), RuntimeSettings().secrets_dir,
                           problems=problems)
    if problems:
        raise ConfigError(problems[0][1].message, fix=problems[0][1].fix)
    return value


def resolve_values(
    data: Any,
    env: Mapping[str, str],
    secrets_dir: Path | None = None,
    *,
    path: tuple[str | int, ...] = (),
    problems: list[tuple[tuple[str | int, ...], Problem]] | None = None,
) -> Any:
    """Replace `env:NAME`, `env:NAME:-default` and `secret:name` strings with their values. A missing value
    is reported (with its config path) in `problems` and left as None."""
    if isinstance(data, dict):
        return {k: resolve_values(v, env, secrets_dir, path=(*path, k), problems=problems) for k, v in data.items()}
    if isinstance(data, list):
        return [resolve_values(v, env, secrets_dir, path=(*path, i), problems=problems) for i, v in enumerate(data)]
    if not isinstance(data, str):
        return data
    if data.startswith("service:"):  # how a credential is used, then where it is: `service:env:NAME`
        key = resolve_values(data.removeprefix("service:"), env, secrets_dir, path=path, problems=problems)
        return None if key is None else Given.of(data, f"service:{key}")
    if data.startswith("env:"):
        name, _, default = data[4:].partition(":-")
        if name in env:
            return Given.of(data, env[name])
        if default or data.endswith(":-"):
            return Given.of(data, default)
        if problems is not None:
            problems.append((path, Problem(code="config.env_missing", message=f"environment variable {name} is not set",
                                           fix=f"set {name} in the environment or in .env")))
        return None
    if data.startswith("secret:"):
        name = data[7:]
        file = (secrets_dir or Path("secrets")) / name
        if file.is_file():
            return Given.of(data, file.read_text(encoding="utf-8").strip())
        if problems is not None:
            problems.append((path, Problem(code="config.secret_missing", message=f"secret '{name}' not found at {file}",
                                           fix=f"write the secret to {file} or set KEYSTONE_SECRETS_DIR")))
        return None
    return data

"""`storage:` in keystone.yaml: where chats, held results and waiting runs are kept. Without it they live in memory and
end with the process.

```yaml
storage:
  url: env:KEYSTONE_DATABASE_URL    # postgresql://user:password@host/name
```
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, SecretStr

from keystone.core.strict import Strict


class StorageConfig(Strict):

    url: SecretStr | None = Field(default=None, description=(
        "a Postgres database, `postgresql://user:password@host/name` (use env:NAME, never the password); without it, "
        "chats are kept in memory and end with the process"))
    pool_size: int = Field(default=10, gt=0, description="connections one process may hold")
    timeout_seconds: float = Field(default=10.0, gt=0, description="how long to wait for a free connection")
    migrate: bool = Field(default=True, description="bring the tables up to date at start; off, `keystone migrate` "
                          "does it and an outdated database is refused")
    keep_states: Annotated[int, Field(ge=0)] | Literal["all"] = Field(default=20, description=(
        "questions of a chat, counted from the newest, that a person can still change: the state each ended with is "
        "kept and the steps between go. `all` keeps every step, as LangGraph does, for a graph of yours that goes back "
        "to one"))
    checkpoint_types: list[str] = Field(default_factory=list, description=(
        "classes of your own that a graph's state may hold, as `pkg.mod:Class`: a checkpoint never rebuilds others"))

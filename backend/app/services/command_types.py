"""Command type registry: the backend side of the two-layer allowlist (ADR 0005).

Only types listed here can ever be created. Parameters are validated with strict Pydantic
models (unknown fields forbidden). The agent enforces its own, independent local policy.
"""

from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)


class CommandValidationError(Exception):
    """Unknown command type or invalid parameters (the HTTP 422 equivalent)."""

    def __init__(self, message: str, errors: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or []


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoParams(_Params):
    pass


class ServiceRestartParams(_Params):
    service: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.@-]{1,64}$")]


class DiskCleanupParams(_Params):
    path: Annotated[str, Field(min_length=1, max_length=4096)]
    older_than_minutes: Annotated[int, Field(ge=0, le=525_600)]
    glob: Annotated[str, Field(min_length=1, max_length=255)] = "*"

    @field_validator("path")
    @classmethod
    def _absolute(cls, v: str) -> str:
        # Traversal ("..") is deliberately NOT rejected here: the agent resolves the real path
        # and rejects it against its own policy (second layer, reported as rejected_by_agent).
        if not v.startswith("/") or "\x00" in v:
            raise ValueError("path must be absolute and contain no NUL")
        return v

    @field_validator("glob")
    @classmethod
    def _plain_glob(cls, v: str) -> str:
        if "/" in v or "\x00" in v or v in (".", ".."):
            raise ValueError("glob matches file names in one directory: no '/' allowed")
        return v


class KillTopParams(_Params):
    by: Literal["cpu", "mem"]
    # Guard (both or neither): kill only if the current top process is exactly this pid + name.
    expect_pid: Annotated[int, Field(ge=1, le=2**22)] | None = None
    expect_name: Annotated[str, Field(min_length=1, max_length=255)] | None = None

    @model_validator(mode="after")
    def _guard_complete(self) -> "KillTopParams":
        if (self.expect_pid is None) != (self.expect_name is None):
            raise ValueError("expect_pid and expect_name must be given together")
        return self


@dataclass(frozen=True)
class CommandType:
    name: str
    params_model: type[_Params]
    timeout_seconds: int  # default per-command timeout (agent kills the action after this)


REGISTRY: dict[str, CommandType] = {
    t.name: t
    for t in (
        CommandType("diagnostics.collect", NoParams, 30),
        CommandType("service.restart", ServiceRestartParams, 90),
        CommandType("disk.cleanup", DiskCleanupParams, 120),
        CommandType("process.kill_top", KillTopParams, 30),
    )
}


def validate_command(type_: str, params: dict[str, Any]) -> tuple[CommandType, dict[str, Any]]:
    """Return the registry entry and the normalized params, or raise CommandValidationError."""
    ctype = REGISTRY.get(type_)
    if ctype is None:
        raise CommandValidationError(
            f"unknown command type {type_!r} (known: {', '.join(sorted(REGISTRY))})"
        )
    try:
        model = ctype.params_model.model_validate(params)
    except ValidationError as e:
        errors = [{"loc": list(x["loc"]), "msg": x["msg"], "type": x["type"]} for x in e.errors()]
        detail = "; ".join(
            f"{'.'.join(map(str, x['loc'])) or 'params'}: {x['msg']}" for x in errors
        )
        raise CommandValidationError(f"invalid params for {type_}: {detail}", errors) from e
    data = model.model_dump()
    fields = type(model).model_fields
    # Optional params whose default is None are omitted when unset (kill_top guard).
    return ctype, {k: v for k, v in data.items() if v is not None or fields[k].default is not None}

"""The job declaration.

Field names follow SkyPilot's task YAML where a field means the same thing
(`resources`, `envs`, `setup`, `run`), so existing knowledge and docs carry over.
Fields SkyPilot has but we do not list are rejected: the platform, not the job,
decides teardown, recovery and networking. `max_runtime` and `collect` are ours.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_DURATION = re.compile(r"^(\d+)\s*(s|m|h)$")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600}
RESERVED_ENV_PREFIXES = ("CVR_", "SKYPILOT_")
# The user's run script is passed through a shell here-document with this delimiter.
HEREDOC_DELIMITER = "CVR_RUN_SCRIPT_EOF_5d1c9e"


def parse_duration(value: str) -> int:
    match = _DURATION.match(value.strip().lower())
    if not match:
        raise ValueError(f"duration {value!r} must look like 90s, 30m or 2h")
    seconds = int(match.group(1)) * _UNIT_SECONDS[match.group(2)]
    if seconds <= 0:
        raise ValueError("duration must be greater than zero")
    return seconds


class ResourceChoice(BaseModel):
    """One acceptable machine shape. Same names as SkyPilot's `resources`."""

    model_config = ConfigDict(extra="forbid")

    infra: str | None = None
    accelerators: str | dict[str, int] | None = None
    cpus: str | int | None = None
    memory: str | int | None = None
    instance_type: str | None = None
    use_spot: bool | None = None
    disk_size: int | None = Field(default=None, gt=0)
    image_id: str | None = None
    labels: dict[str, str] | None = None

    def infra_names(self) -> list[str]:
        return [self.infra.split("/")[0].lower()] if self.infra else []


class Resources(ResourceChoice):
    # Alternatives, as in SkyPilot: `any_of` lets the cheapest win, `ordered` is a preference list.
    any_of: list[ResourceChoice] | None = None
    ordered: list[ResourceChoice] | None = None

    @model_validator(mode="after")
    def _one_kind_of_alternative(self) -> Resources:
        if self.any_of and self.ordered:
            raise ValueError("use either any_of or ordered, not both")
        return self

    def infra_names(self) -> list[str]:
        names = super().infra_names()
        for choice in (self.any_of or []) + (self.ordered or []):
            names += choice.infra_names()
        return names


class Collect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Every file under this directory is uploaded when the run ends. A relative path
    # is taken from the directory the run command starts in.
    output_dir: str = "cvr-output"
    # Record the GPU's power and clock limits, which differ silently between hosts.
    host_facts: bool = True


class JobSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9]([a-z0-9-]{0,38}[a-z0-9])?$")
    resources: Resources = Field(default_factory=Resources)
    envs: dict[str, str] = Field(default_factory=dict)
    setup: str | None = None
    run: str = Field(min_length=1)
    max_runtime: str = "1h"
    collect: Collect = Field(default_factory=Collect)

    @field_validator("envs")
    @classmethod
    def _no_reserved_envs(cls, envs: dict[str, str]) -> dict[str, str]:
        for key in envs:
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                raise ValueError(f"env name {key!r} is not a valid shell variable name")
            if key.upper().startswith(RESERVED_ENV_PREFIXES):
                raise ValueError(f"env name {key!r} uses a reserved prefix {RESERVED_ENV_PREFIXES}")
        return envs

    @field_validator("max_runtime")
    @classmethod
    def _valid_duration(cls, value: str) -> str:
        parse_duration(value)
        return value

    @field_validator("run", "setup")
    @classmethod
    def _no_delimiter(cls, value: str | None) -> str | None:
        if value and HEREDOC_DELIMITER in value:
            raise ValueError(f"script must not contain the reserved marker {HEREDOC_DELIMITER}")
        return value

    @property
    def max_runtime_seconds(self) -> int:
        return parse_duration(self.max_runtime)


class SpecError(ValueError):
    pass


def validate_spec(raw: Any, *, enabled_infra: set[str], max_runtime_cap: int) -> JobSpec:
    """Parse a submitted declaration, or raise SpecError with a message for the submitter."""
    from pydantic import ValidationError

    if not isinstance(raw, dict):
        raise SpecError("the job declaration must be a YAML mapping")
    try:
        spec = JobSpec.model_validate(raw)
    except ValidationError as exc:
        lines = [
            f"{'.'.join(str(p) for p in err['loc']) or 'job'}: {err['msg']}" for err in exc.errors()
        ]
        raise SpecError("; ".join(lines)) from exc
    for name in spec.resources.infra_names():
        if name not in enabled_infra:
            raise SpecError(
                f"resources.infra: {name!r} is not enabled; choose from {sorted(enabled_infra)}"
            )
    if spec.max_runtime_seconds > max_runtime_cap:
        raise SpecError(f"max_runtime: at most {max_runtime_cap // 3600}h is allowed")
    return spec

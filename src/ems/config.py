"""Station configuration: loaded once at startup from a YAML file."""

import os
from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

CONFIG_ENV_VAR = "EMS_CONFIG"
DEFAULT_CONFIG_PATH = Path("config/station.yaml")


class ConfigError(Exception):
    """The station config is missing or invalid. The message is meant for humans."""


class ChargerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    id: str = Field(pattern=r"^[A-Za-z0-9._-]+$", description="Used in URLs, e.g. CP-1")
    max_power_kw: float = Field(gt=0, description="Shared by all of the charger's connectors")
    min_power_kw: float = Field(default=0, ge=0, description="Lowest power a session can run at")
    connectors: int = Field(ge=1, description="Numbered 1..n")

    @model_validator(mode="after")
    def _min_not_above_max(self) -> Self:
        if self.min_power_kw > self.max_power_kw:
            raise ValueError(
                f"min_power_kw ({self.min_power_kw}) is above max_power_kw ({self.max_power_kw})"
            )
        return self


class StationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    grid_capacity_kw: float = Field(gt=0)
    chargers: list[ChargerConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_charger_ids(self) -> Self:
        ids = [charger.id for charger in self.chargers]
        duplicates = sorted({charger_id for charger_id in ids if ids.count(charger_id) > 1})
        if duplicates:
            raise ValueError(f"duplicate charger ids: {', '.join(duplicates)}")
        return self


def config_path_from_env() -> Path:
    return Path(os.environ.get(CONFIG_ENV_VAR, DEFAULT_CONFIG_PATH))


def load_station_config(path: Path) -> StationConfig:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"Station config not found: {path} (set {CONFIG_ENV_VAR} to its path)"
        ) from None
    except yaml.YAMLError as error:
        raise ConfigError(f"Station config {path} is not valid YAML:\n{error}") from None

    if not isinstance(raw, dict):
        raise ConfigError(f"Station config {path} must be a YAML mapping, got: {raw!r}")

    try:
        return StationConfig.model_validate(raw)
    except ValidationError as error:
        problems = "\n".join(
            f"  - {_location(err['loc'])}: {err['msg']}" for err in error.errors(include_url=False)
        )
        raise ConfigError(f"Station config {path} is invalid:\n{problems}") from None


def _location(loc: tuple[int | str, ...]) -> str:
    """('chargers', 1, 'max_power_kw') -> 'chargers[1].max_power_kw'."""
    out = ""
    for part in loc:
        out += f"[{part}]" if isinstance(part, int) else f".{part}" if out else str(part)
    return out or "(top level)"

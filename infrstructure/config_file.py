from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from infrstructure.config import Config


SUPPORTED_CONFIG_SUFFIXES = {".json"}


def _to_path(path: str | Path) -> Path:
    return path if isinstance(path, Path) else Path(path)


def _validate_suffix(path: Path) -> None:
    if path.suffix.lower() not in SUPPORTED_CONFIG_SUFFIXES:
        raise ValueError(
            f"Unsupported config file format: {path.suffix or '<none>'}. "
            f"Supported formats: {', '.join(sorted(SUPPORTED_CONFIG_SUFFIXES))}"
        )


def config_from_dict(data: Mapping[str, Any] | Config) -> Config:
    if isinstance(data, Config):
        return data.model_copy(deep=True)
    if not isinstance(data, Mapping):
        raise TypeError("config data must be a mapping or Config instance")
    return Config.model_validate(dict(data))


def config_to_dict(config: Config | Mapping[str, Any]) -> dict[str, Any]:
    normalized = config if isinstance(config, Config) else config_from_dict(config)
    return normalized.model_dump(mode="json", exclude_none=True)


def load_config(path: str | Path) -> Config:
    file_path = _to_path(path)
    _validate_suffix(file_path)
    with file_path.open("r", encoding="utf-8") as file:
        data = json.load(file)
    return config_from_dict(data)


def save_config(
    config: Config | Mapping[str, Any],
    path: str | Path,
    *,
    create_parent: bool = True,
    indent: int = 2,
) -> Path:
    file_path = _to_path(path)
    _validate_suffix(file_path)
    if create_parent:
        file_path.parent.mkdir(parents=True, exist_ok=True)

    payload = config_to_dict(config)
    with file_path.open("w", encoding="utf-8", newline="\n") as file:
        json.dump(payload, file, ensure_ascii=False, indent=indent)
        file.write("\n")
    return file_path


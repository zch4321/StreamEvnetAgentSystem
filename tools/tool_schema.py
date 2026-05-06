from __future__ import annotations

import inspect
import types
from pathlib import Path
from typing import Any, Callable, Union, get_args, get_origin, get_type_hints

from pydantic import BaseModel

from domain.domain import Tool, ToolParameter


def _unwrap_optional(annotation: Any) -> Any:
    origin = get_origin(annotation)
    if origin not in (Union, types.UnionType):
        return annotation

    non_none_args = [arg for arg in get_args(annotation) if arg is not type(None)]
    if len(non_none_args) == 1:
        return non_none_args[0]
    return annotation


def map_annotation_to_tool_type(annotation: Any) -> str:
    """Map a Python type annotation to the flat tool parameter type used by this repo."""
    annotation = _unwrap_optional(annotation)
    origin = get_origin(annotation)

    if annotation in (str, Path):
        return "string"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    if annotation is bool:
        return "boolean"

    if annotation in (list, tuple, set) or origin in (list, tuple, set):
        return "array"
    if annotation is dict or origin is dict:
        return "object"
    if inspect.isclass(annotation) and issubclass(annotation, BaseModel):
        return "object"

    return "string"


def parse_tool_docstring(func: Callable[..., Any]) -> tuple[str, dict[str, str]]:
    """Extract a short tool description and per-parameter descriptions from a docstring."""
    doc = inspect.getdoc(func) or ""
    if not doc:
        return "", {}

    lines = doc.splitlines()
    summary = lines[0].strip()
    param_descriptions: dict[str, str] = {}
    in_args_section = False

    for raw_line in lines[1:]:
        stripped = raw_line.strip()

        if stripped in {"Args:", "Arguments:", "Parameters:"}:
            in_args_section = True
            continue

        if stripped.startswith(":param "):
            body = stripped[len(":param "):]
            if ":" in body:
                name, description = body.split(":", 1)
                param_descriptions[name.strip()] = description.strip()
            continue

        if not in_args_section:
            continue

        if not stripped:
            continue

        if not raw_line.startswith((" ", "\t")):
            in_args_section = False
            continue

        if ":" in stripped:
            name, description = stripped.split(":", 1)
            param_descriptions[name.strip()] = description.strip()

    return summary, param_descriptions


def build_tool_from_callable(func: Callable[..., Any]) -> Tool:
    """Build a Tool definition from a Python callable's signature and docstring."""
    signature = inspect.signature(func)
    type_hints = get_type_hints(func)
    description, param_descriptions = parse_tool_docstring(func)

    parameters: list[ToolParameter] = []
    for name, parameter in signature.parameters.items():
        if parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            raise TypeError(f"Tool function does not support *args or **kwargs: {func.__name__}")

        if name.startswith("_"):
            continue

        annotation = type_hints.get(name, str)
        required = parameter.default is inspect.Parameter.empty
        parameters.append(
            ToolParameter(
                name=name,
                type=map_annotation_to_tool_type(annotation),
                description=param_descriptions.get(name, ""),
                required=required,
            )
        )

    return Tool(name=func.__name__, description=description, parameters=parameters)

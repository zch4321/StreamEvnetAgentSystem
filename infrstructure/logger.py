from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import TextIO

from infrstructure.config import LoggingConfig

DEFAULT_LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
DEFAULT_DATE_FORMAT = "%H:%M:%S"


def _coerce_level(level: int | str) -> int:
	if isinstance(level, int):
		return level

	normalized = level.upper()
	numeric_level = logging.getLevelName(normalized)
	if isinstance(numeric_level, int):
		return numeric_level
	raise ValueError(f"Unsupported log level: {level}")


def coerce_log_level(level: int | str) -> int:
	"""Convert a textual or numeric log level into a numeric logging level."""
	return _coerce_level(level)


class ApplicationLogFormatter(logging.Formatter):
	"""Formatter for the application log file.

	Event records may attach ``event_type_name`` so the application log stores only a
	brief event label, while ordinary logs still keep their original messages.
	"""

	def format(self, record: logging.LogRecord) -> str:
		event_type_name = getattr(record, "event_type_name", None)
		if event_type_name is None:
			return super().format(record)

		original_msg = record.msg
		original_args = record.args
		record.msg = f"event={event_type_name}"
		record.args = ()
		try:
			return super().format(record)
		finally:
			record.msg = original_msg
			record.args = original_args


def _build_handlers(
	config: LoggingConfig,
	*,
	stream: TextIO | None,
	default_format: str,
	default_datefmt: str,
) -> list[logging.Handler]:
	handlers: list[logging.Handler] = []

	console_handler = logging.StreamHandler(stream or sys.stdout)
	console_handler.setLevel(_coerce_level(config.level))
	console_handler.setFormatter(logging.Formatter(default_format, default_datefmt))
	handlers.append(console_handler)

	app_file_config = config.app_file
	if app_file_config.is_enabled():
		path_text = app_file_config.path
		assert path_text is not None
		path = Path(path_text)
		path.parent.mkdir(parents=True, exist_ok=True)
		mode = "a" if app_file_config.append else "w"
		file_handler = logging.FileHandler(path, mode=mode, encoding="utf-8")
		file_handler.setLevel(_coerce_level(app_file_config.level))
		file_handler.setFormatter(
			ApplicationLogFormatter(
				app_file_config.format or default_format,
				app_file_config.date_format or default_datefmt,
			)
		)
		handlers.append(file_handler)

	return handlers


def configure_logging(
	level: int | str | LoggingConfig = logging.INFO,
	*,
	stream: TextIO | None = None,
	fmt: str = DEFAULT_LOG_FORMAT,
	datefmt: str = DEFAULT_DATE_FORMAT,
	force: bool = True,
	capture_warnings: bool = True,
) -> logging.Logger:
	"""Configure process-wide console logging.

	Args:
		level: Logging level name or numeric level.
		stream: Output stream. Defaults to stdout so test runners show logs inline.
		fmt: Log record format string.
		datefmt: Timestamp format.
		force: Whether to replace existing root handlers.
		capture_warnings: Whether Python warnings should be routed into logging.

	Returns:
		The configured root logger.
	"""
	config_model: LoggingConfig | None = None
	configured_level: int | str = level
	if isinstance(level, LoggingConfig):
		config_model = level
		configured_level = config_model.level
		fmt = config_model.format
		datefmt = config_model.date_format
		force = config_model.force
		capture_warnings = config_model.capture_warnings
		handlers = _build_handlers(config_model, stream=stream, default_format=fmt, default_datefmt=datefmt)
	else:
		output_stream = stream or sys.stdout
		handlers = [logging.StreamHandler(output_stream)]
		handlers[0].setFormatter(logging.Formatter(fmt, datefmt))

	numeric_level = _coerce_level(configured_level)
	logging.basicConfig(
		level=numeric_level,
		handlers=handlers,
		force=force,
	)
	logging.captureWarnings(capture_warnings)

	root_logger = logging.getLogger()
	root_logger.setLevel(numeric_level)
	return root_logger


def get_logger(name: str | None = None) -> logging.Logger:
	"""Return a module logger that follows the centralized logging configuration."""
	return logging.getLogger(name)


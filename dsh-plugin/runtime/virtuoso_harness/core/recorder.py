"""Append real RAMIC calls in execution order, before SKILL value parsing."""

import logging
from pathlib import Path

from ..output import json_line, redact_value


class Recorder:
    def __init__(self, directory: Path):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "skill.jsonl"
        with self.path.open("a", encoding="utf-8"):
            self.path.chmod(0o600)
        self.count = 0

    def capture(self, expression, result, token):
        sample = {
            "input": expression,
            "status": result.status.value,
            "output": result.output,
            "errors": result.errors,
            "warnings": result.warnings,
        }
        try:
            with self.path.open("a", encoding="utf-8") as out:
                out.write(json_line(redact_value(sample, token)) + "\n")
            self.count += 1
        except OSError:
            # A failed recording must never turn an already-saved edit into a retry.
            logging.exception("Cannot append SKILL recording")

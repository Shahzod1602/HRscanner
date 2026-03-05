"""
Run-state checkpointing.

Persists which application IDs have been fully processed so a crashed/
interrupted run can resume without re-scoring already-completed items.

File format: newline-delimited application IDs (appended, not rewritten).
A companion JSON sidecar stores per-job progress counters.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


class Checkpoint:
    def __init__(self, path: str) -> None:
        self._path = Path(path)
        self._done_path = Path(path).with_suffix(".done")
        self._done: set[str] = set()
        self._state: dict = {}
        self._load()

    # ------------------------------------------------------------------ #
    # Public API                                                            #
    # ------------------------------------------------------------------ #

    def is_done(self, application_id: str) -> bool:
        return str(application_id) in self._done

    def mark_done(self, application_id: str) -> None:
        aid = str(application_id)
        if aid not in self._done:
            self._done.add(aid)
            with self._done_path.open("a") as f:
                f.write(aid + "\n")

    def set_state(self, key: str, value: object) -> None:
        self._state[key] = value
        self._save_state()

    def get_state(self, key: str, default: object = None) -> object:
        return self._state.get(key, default)

    def done_count(self) -> int:
        return len(self._done)

    def reset(self) -> None:
        self._done.clear()
        self._state.clear()
        if self._done_path.exists():
            self._done_path.unlink()
        if self._path.exists():
            self._path.unlink()
        logger.info("Checkpoint reset.")

    # ------------------------------------------------------------------ #
    # Private                                                               #
    # ------------------------------------------------------------------ #

    def _load(self) -> None:
        if self._done_path.exists():
            with self._done_path.open() as f:
                self._done = {line.strip() for line in f if line.strip()}
            logger.info("Checkpoint: %d applications already processed.", len(self._done))

        if self._path.exists():
            try:
                with self._path.open() as f:
                    self._state = json.load(f)
            except json.JSONDecodeError:
                logger.warning("Checkpoint state file corrupt; starting fresh.")
                self._state = {}

    def _save_state(self) -> None:
        tmp = self._path.with_suffix(".tmp")
        with tmp.open("w") as f:
            json.dump(self._state, f, indent=2)
        os.replace(tmp, self._path)

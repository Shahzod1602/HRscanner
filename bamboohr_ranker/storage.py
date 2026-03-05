"""
SQLite storage layer.

Tables:
  candidate_scores  – one row per (application_id), keyed by resume_hash for dedup
  job_rankings      – one row per job_id with top-10 JSON snapshot
"""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator

logger = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS candidate_scores (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id  TEXT    NOT NULL UNIQUE,
    job_id          TEXT    NOT NULL,
    job_title       TEXT,
    candidate_first TEXT,
    candidate_last  TEXT,
    resume_hash     TEXT,
    score           INTEGER,
    years_relevant  REAL,
    recommendation  TEXT,
    strengths       TEXT,   -- JSON array
    gaps            TEXT,   -- JSON array
    summary         TEXT,
    scored_at       TEXT    DEFAULT (datetime('now')),
    parse_error     TEXT    -- non-null if resume could not be parsed
);

CREATE TABLE IF NOT EXISTS job_rankings (
    job_id      TEXT PRIMARY KEY,
    job_title   TEXT,
    ranked_at   TEXT DEFAULT (datetime('now')),
    top10_json  TEXT   -- JSON array of top-10 score rows
);

CREATE INDEX IF NOT EXISTS idx_cs_job_id     ON candidate_scores(job_id);
CREATE INDEX IF NOT EXISTS idx_cs_resume_hash ON candidate_scores(resume_hash);
"""


class Storage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None

    def connect(self) -> None:
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(DDL)
        self._conn.commit()
        logger.info("SQLite database: %s", Path(self.db_path).resolve())

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    @contextmanager
    def _cursor(self) -> Generator[sqlite3.Cursor, None, None]:
        assert self._conn is not None, "Storage.connect() must be called first"
        cur = self._conn.cursor()
        try:
            yield cur
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        finally:
            cur.close()

    # ------------------------------------------------------------------ #
    # candidate_scores                                                      #
    # ------------------------------------------------------------------ #

    def upsert_score(
        self,
        application_id: str,
        job_id: str,
        job_title: str,
        candidate_first: str,
        candidate_last: str,
        resume_hash: str | None,
        score_data: dict,
        parse_error: str | None = None,
    ) -> None:
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO candidate_scores
                    (application_id, job_id, job_title,
                     candidate_first, candidate_last,
                     resume_hash, score, years_relevant, recommendation,
                     strengths, gaps, summary, parse_error)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(application_id) DO UPDATE SET
                    resume_hash     = excluded.resume_hash,
                    score           = excluded.score,
                    years_relevant  = excluded.years_relevant,
                    recommendation  = excluded.recommendation,
                    strengths       = excluded.strengths,
                    gaps            = excluded.gaps,
                    summary         = excluded.summary,
                    parse_error     = excluded.parse_error,
                    scored_at       = datetime('now')
                """,
                (
                    str(application_id),
                    str(job_id),
                    job_title,
                    candidate_first,
                    candidate_last,
                    resume_hash,
                    score_data.get("score"),
                    score_data.get("years_relevant"),
                    score_data.get("recommendation"),
                    json.dumps(score_data.get("strengths", [])),
                    json.dumps(score_data.get("gaps", [])),
                    score_data.get("summary"),
                    parse_error,
                ),
            )

    def get_score_by_application(self, application_id: str) -> dict | None:
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM candidate_scores WHERE application_id = ?",
                (str(application_id),),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def get_scores_for_job(self, job_id: str) -> list[dict]:
        with self._cursor() as cur:
            cur.execute(
                "SELECT * FROM candidate_scores WHERE job_id = ? ORDER BY score DESC",
                (str(job_id),),
            )
            return [dict(r) for r in cur.fetchall()]

    def resume_already_scored(self, resume_hash: str, job_id: str) -> dict | None:
        """Return existing score if we already scored this exact resume for this job."""
        with self._cursor() as cur:
            cur.execute(
                """SELECT * FROM candidate_scores
                   WHERE resume_hash = ? AND job_id = ? LIMIT 1""",
                (resume_hash, str(job_id)),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    # ------------------------------------------------------------------ #
    # job_rankings                                                          #
    # ------------------------------------------------------------------ #

    def upsert_ranking(self, job_id: str, job_title: str, top10: list[dict]) -> None:
        with self._cursor() as cur:
            cur.execute(
                """
                INSERT INTO job_rankings (job_id, job_title, top10_json)
                VALUES (?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    job_title  = excluded.job_title,
                    top10_json = excluded.top10_json,
                    ranked_at  = datetime('now')
                """,
                (str(job_id), job_title, json.dumps(top10)),
            )

    def get_all_rankings(self) -> list[dict]:
        with self._cursor() as cur:
            cur.execute("SELECT * FROM job_rankings ORDER BY ranked_at DESC")
            return [dict(r) for r in cur.fetchall()]

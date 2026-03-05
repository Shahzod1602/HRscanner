"""
Core ranking engine.

Orchestrates: API → download → parse → score → store → rank.
Uses asyncio semaphores for controlled concurrency.
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from .api_client import BambooHRClient
from .checkpoint import Checkpoint
from .config import Config
from .llm_scorer import LLMScorer
from .reporter import write_html_report, write_json_reports
from .resume_parser import extract_text
from .storage import Storage

logger = logging.getLogger(__name__)


class RankingEngine:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.storage = Storage(config.db_path)
        self.checkpoint = Checkpoint(config.checkpoint_path)
        self.scorer = LLMScorer(config)

        self._dl_sem = asyncio.Semaphore(config.max_concurrent_downloads)
        self._score_sem = asyncio.Semaphore(config.max_concurrent_scoring)

    # ------------------------------------------------------------------ #
    # Main entry point                                                      #
    # ------------------------------------------------------------------ #

    async def run(
        self,
        start_page: int = 1,
        max_pages: int | None = None,
    ) -> None:
        self.storage.connect()

        async with BambooHRClient(self.config) as client:
            jobs = await client.list_jobs(start_page=start_page, max_pages=max_pages)
            if not jobs:
                logger.warning("No jobs returned from BambooHR. Check your API key and subdomain.")
                return

            logger.info("Processing %d jobs …", len(jobs))

            for job in jobs:
                job_id = str(job.get("id") or job.get("jobId") or "unknown")
                # Real API: title is {"id": null, "label": "..."}
                title_field = job.get("title") or job.get("jobTitle") or job.get("name") or {}
                if isinstance(title_field, dict):
                    job_title = str(title_field.get("label") or f"Job {job_id}")
                else:
                    job_title = str(title_field) or f"Job {job_id}"
                job_description = job.get("description") or job.get("jobDescription")

                await self._process_job(client, job_id, job_title, job_description, max_pages)

        # Generate reports
        all_rankings = self.storage.get_all_rankings()
        write_json_reports(all_rankings, self.config.output_dir)
        write_html_report(all_rankings, self.config.output_dir)

        await self.scorer.close()
        self.storage.close()
        logger.info("Done. Reports written to: %s/", self.config.output_dir)

    # ------------------------------------------------------------------ #
    # Per-job processing                                                    #
    # ------------------------------------------------------------------ #

    async def _process_job(
        self,
        client: BambooHRClient,
        job_id: str,
        job_title: str,
        job_description: str | None,
        max_pages: int | None,
    ) -> None:
        logger.info("[Job %s] %s – collecting applications …", job_id, job_title)

        tasks: list[asyncio.Task] = []
        async for app in client.list_applications(job_id, max_pages=max_pages):
            app_id = str(app.get("id") or app.get("applicationId") or "")
            if not app_id:
                logger.debug("Skipping application with no id: %s", list(app.keys())[:8])
                continue

            if self.checkpoint.is_done(app_id):
                logger.debug("[Job %s] Application %s already processed; skipping.", job_id, app_id)
                continue

            task = asyncio.create_task(
                self._process_application(client, job_id, job_title, job_description, app)
            )
            tasks.append(task)

        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for i, r in enumerate(results):
                if isinstance(r, Exception):
                    logger.error("[Job %s] Application task %d failed: %s", job_id, i, r)

        # Build top-10 ranking for this job
        scores = self.storage.get_scores_for_job(job_id)
        top10 = scores[:10]
        self.storage.upsert_ranking(job_id, job_title, top10)

        logger.info(
            "[Job %s] Ranked %d candidates. Top score: %s",
            job_id,
            len(scores),
            top10[0].get("score") if top10 else "N/A",
        )

    # ------------------------------------------------------------------ #
    # Per-application processing                                            #
    # ------------------------------------------------------------------ #

    async def _process_application(
        self,
        client: BambooHRClient,
        job_id: str,
        job_title: str,
        job_description: str | None,
        app: dict,
    ) -> None:
        app_id = str(app.get("id") or app.get("applicationId") or "")
        # Real API: applicant info is nested under "applicant" key
        applicant = app.get("applicant") or {}
        candidate_first = str(applicant.get("firstName") or app.get("firstName") or "")
        candidate_last = str(applicant.get("lastName") or app.get("lastName") or "")
        candidate_name = f"{candidate_first} {candidate_last}".strip() or app_id

        # Download resume with concurrency limit
        async with self._dl_sem:
            resume_bytes, content_type, resume_hash = await client.download_resume(app)

        # Check deduplication by hash
        if resume_hash:
            existing = self.storage.resume_already_scored(resume_hash, job_id)
            if existing:
                logger.debug(
                    "[Job %s] Resume hash %s already scored; reusing score for %s.",
                    job_id,
                    resume_hash[:8],
                    candidate_name,
                )
                # Store with this application's metadata pointing to the existing score
                self.storage.upsert_score(
                    application_id=app_id,
                    job_id=job_id,
                    job_title=job_title,
                    candidate_first=candidate_first,
                    candidate_last=candidate_last,
                    resume_hash=resume_hash,
                    score_data=existing,
                )
                self.checkpoint.mark_done(app_id)
                return

        # Build applicant metadata for LLM context (used when resume unavailable)
        applicant = app.get("applicant") or {}
        meta_lines = [f"Candidate: {candidate_name}"]
        if applicant.get("email"):
            meta_lines.append(f"Email: {applicant['email']}")
        if applicant.get("source"):
            meta_lines.append(f"Source: {applicant['source']}")
        if applicant.get("availableStartDate"):
            meta_lines.append(f"Available: {applicant['availableStartDate']}")
        edu = applicant.get("education") or {}
        if edu.get("institution"):
            meta_lines.append(f"Institution: {edu['institution']}")
        edu_level = (edu.get("level") or {}).get("label")
        if edu_level:
            meta_lines.append(f"Education: {edu_level}")
        applicant_meta = "\n".join(meta_lines)

        # Parse resume
        parse_error: str | None = None
        if resume_bytes and content_type:
            resume_text = extract_text(resume_bytes, content_type, self.config.max_resume_chars)
            if resume_text.startswith("[unable to parse"):
                parse_error = resume_text
                resume_text = applicant_meta
        else:
            resume_text = applicant_meta
            parse_error = "No resume file available via API"

        # Score with LLM, respecting concurrency limit
        async with self._score_sem:
            score_data = await self.scorer.score(
                job_title=job_title,
                resume_text=resume_text,
                job_description=job_description,
                candidate_name=candidate_name,
            )

        logger.info(
            "[Job %s] Scored %s → %d (%s)",
            job_id,
            candidate_name,
            score_data["score"],
            score_data["recommendation"],
        )

        # Persist
        self.storage.upsert_score(
            application_id=app_id,
            job_id=job_id,
            job_title=job_title,
            candidate_first=candidate_first,
            candidate_last=candidate_last,
            resume_hash=resume_hash,
            score_data=score_data,
            parse_error=parse_error,
        )
        self.checkpoint.mark_done(app_id)

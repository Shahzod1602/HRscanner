"""
BambooHR ATS API client.

Actual endpoints (discovered from vsitechnologies account):
  GET /v1/applicant_tracking/jobs
  GET /v1/applicant_tracking/jobs/{job_id}/applications
  Resume download: resumeFileId present but no public download endpoint found;
                   scoring proceeds with applicant metadata only.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any, AsyncIterator

import httpx

from .config import Config

logger = logging.getLogger(__name__)


class BambooHRClient:
    def __init__(self, config: Config) -> None:
        self.config = config
        self._auth = (config.bamboohr_api_key, "x")
        self._base = config.ats_base_url()
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "BambooHRClient":
        self._client = httpx.AsyncClient(
            auth=self._auth,
            headers={"Accept": "application/json"},
            timeout=self.config.http_timeout,
            follow_redirects=True,
        )
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._client:
            await self._client.aclose()

    # ------------------------------------------------------------------ #
    # Retry logic                                                           #
    # ------------------------------------------------------------------ #

    async def _get(self, url: str, params: dict | None = None) -> Any:
        cfg = self.config
        delay = cfg.retry_base_delay

        for attempt in range(cfg.max_retries + 1):
            try:
                resp = await self._client.get(url, params=params)  # type: ignore[union-attr]

                if resp.status_code in (429, 503):
                    wait = float(resp.headers.get("Retry-After", delay))
                    logger.warning("Rate-limited (%s). Waiting %.1fs.", resp.status_code, wait)
                    await asyncio.sleep(wait)
                    delay = min(delay * 2, 60)
                    continue

                if resp.status_code >= 500:
                    logger.warning("Server error %s. Retry %d/%d in %.1fs.", resp.status_code, attempt + 1, cfg.max_retries, delay)
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 60)
                    continue

                resp.raise_for_status()
                return resp.json()

            except (httpx.TransportError, httpx.TimeoutException) as exc:
                logger.warning("Transport error: %s. Retry %d/%d.", exc, attempt + 1, cfg.max_retries)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

        raise RuntimeError(f"Failed to GET {url} after {cfg.max_retries} retries.")

    async def _get_raw(self, url: str) -> bytes:
        cfg = self.config
        delay = cfg.retry_base_delay

        for attempt in range(cfg.max_retries + 1):
            try:
                chunks: list[bytes] = []
                async with self._client.stream("GET", url) as resp:  # type: ignore[union-attr]
                    if resp.status_code in (429, 503):
                        await asyncio.sleep(float(resp.headers.get("Retry-After", delay)))
                        delay = min(delay * 2, 60)
                        continue
                    if resp.status_code >= 500:
                        await asyncio.sleep(delay)
                        delay = min(delay * 2, 60)
                        continue
                    resp.raise_for_status()
                    async for chunk in resp.aiter_bytes(65536):
                        chunks.append(chunk)
                return b"".join(chunks)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                logger.warning("Stream error: %s. Retry %d/%d.", exc, attempt + 1, cfg.max_retries)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

        raise RuntimeError(f"Failed to download {url} after retries.")

    # ------------------------------------------------------------------ #
    # Jobs  –  GET /v1/applicant_tracking/jobs                             #
    # Response: list of job objects (no pagination wrapper observed)        #
    # ------------------------------------------------------------------ #

    async def list_jobs(self, start_page: int = 1, max_pages: int | None = None) -> list[dict]:
        url = f"{self._base}/applicant_tracking/jobs"
        logger.info("Fetching jobs from %s …", url)
        data = await self._get(url)

        if isinstance(data, list):
            jobs = data
        else:
            # Wrap in case API ever returns a dict
            jobs = data.get("jobs") or data.get("results") or data.get("data") or []
            logger.debug("Jobs response keys: %s", list(data.keys()))

        # Filter open only
        open_jobs = [j for j in jobs if _job_is_open(j)]
        logger.info("Jobs found: %d total, %d open.", len(jobs), len(open_jobs))
        return open_jobs

    # ------------------------------------------------------------------ #
    # Applications  –  GET /v1/applicant_tracking/jobs/{id}/applications   #
    # Response: { "paginationComplete": bool, "applications": [...] }       #
    # ------------------------------------------------------------------ #

    async def list_applications(
        self,
        job_id: str | int,
        start_page: int = 1,
        max_pages: int | None = None,
    ) -> AsyncIterator[dict]:
        url = f"{self._base}/applicant_tracking/jobs/{job_id}/applications"
        page = start_page
        fetched = 0

        while True:
            params: dict[str, Any] = {"page": page}
            logger.debug("Fetching applications job=%s page=%d …", job_id, page)
            data = await self._get(url, params=params)

            if isinstance(data, list):
                batch = data
                done = True
            else:
                batch = data.get("applications") or data.get("results") or data.get("data") or []
                done = bool(data.get("paginationComplete", True))
                if not batch:
                    logger.debug("Applications response keys: %s", list(data.keys()))

            for app in batch:
                yield app

            fetched += 1
            page += 1

            if done or (max_pages and fetched >= max_pages):
                break

    # ------------------------------------------------------------------ #
    # Resume download                                                       #
    # BambooHR ATS doesn't expose a public resume download endpoint via    #
    # the v1 API with standard API keys. We try known paths; if all fail   #
    # we return None and the scorer uses applicant metadata only.           #
    # ------------------------------------------------------------------ #

    async def download_resume(
        self,
        application: dict,
    ) -> tuple[bytes | None, str | None, str | None]:
        app_id = str(application.get("id") or "")
        file_id = str(application.get("resumeFileId") or "")
        applicant_id = str((application.get("applicant") or {}).get("id") or "")

        candidate_urls = []
        if file_id:
            candidate_urls += [
                f"{self._base}/applicant_tracking/files/{file_id}/download",
                f"{self._base}/applicant_tracking/applicants/{applicant_id}/files/{file_id}",
            ]
        if app_id:
            candidate_urls += [
                f"{self._base}/applicant_tracking/applications/{app_id}/resume",
            ]

        for url in candidate_urls:
            try:
                data = await self._get_raw(url)
                sha256 = hashlib.sha256(data).hexdigest()
                ctype = _sniff_content_type(data, url)
                logger.debug("Downloaded resume from %s (%d bytes)", url, len(data))
                return data, ctype, sha256
            except Exception:
                continue

        logger.debug("No resume available for application %s (fileId=%s)", app_id, file_id)
        return None, None, None


# ------------------------------------------------------------------ #
# Helpers                                                               #
# ------------------------------------------------------------------ #

def _job_is_open(job: dict) -> bool:
    status = job.get("status") or {}
    if isinstance(status, dict):
        label = str(status.get("label") or "").lower()
        return label in ("open", "active", "")
    return True


def _sniff_content_type(data: bytes, url: str) -> str:
    if data[:4] == b"%PDF":
        return "application/pdf"
    if data[:2] == b"PK":
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "application/msword"
    lower = url.lower()
    if lower.endswith(".pdf"):
        return "application/pdf"
    if lower.endswith(".docx"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if lower.endswith(".doc"):
        return "application/msword"
    return "application/octet-stream"

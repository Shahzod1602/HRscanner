"""
LLM-based candidate scoring via OpenAI.

Produces a structured JSON score for each (job, candidate) pair.
Retries on JSON parse failure with a targeted "fix JSON" prompt.
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

SCORE_SCHEMA = {
    "score": "int 0-100",
    "years_relevant": "float",
    "recommendation": "one of: Strong Yes | Yes | Maybe | No",
    "strengths": ["list of short strings"],
    "gaps": ["list of short strings"],
    "summary": "2-3 sentence summary",
}

SYSTEM_PROMPT = """\
You are an expert technical recruiter. You evaluate candidate resumes against job requirements and return a structured JSON assessment.

IMPORTANT: Respond with ONLY valid JSON — no markdown fences, no explanation text. Use exactly this schema:
{
  "score": <integer 0-100>,
  "years_relevant": <float, e.g. 3.5>,
  "recommendation": "<Strong Yes | Yes | Maybe | No>",
  "strengths": ["<strength 1>", "<strength 2>", ...],
  "gaps": ["<gap 1>", "<gap 2>", ...],
  "summary": "<2-3 sentence summary>"
}
"""


def _user_prompt(job_title: str, job_description: str | None, resume_text: str) -> str:
    jd_section = ""
    if job_description and job_description.strip():
        jd_section = f"\n\nJOB DESCRIPTION:\n{job_description.strip()[:4000]}"

    return (
        f"JOB TITLE: {job_title}"
        f"{jd_section}"
        f"\n\nRESUME:\n{resume_text}"
        "\n\nScore this candidate."
    )


class LLMScorer:
    def __init__(self, config: Any) -> None:
        self.config = config
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            from openai import AsyncOpenAI  # type: ignore
            self._client = AsyncOpenAI(api_key=self.config.openai_api_key)
        return self._client

    async def score(
        self,
        job_title: str,
        resume_text: str,
        job_description: str | None = None,
        candidate_name: str = "Unknown",
    ) -> dict:
        """
        Score a candidate against a job. Returns parsed score dict.
        Falls back to a default score on unrecoverable errors.
        """
        client = self._get_client()
        prompt = _user_prompt(job_title, job_description, resume_text)

        # First attempt
        raw = await self._call_openai(client, prompt)
        result = _parse_json(raw)

        if result is None:
            logger.warning(
                "JSON parse failed for '%s' / '%s'. Retrying with fix prompt.",
                job_title,
                candidate_name,
            )
            fix_prompt = (
                f"The following is not valid JSON. Fix it so it is valid JSON only, "
                f"matching the schema. Return only valid JSON:\n\n{raw}"
            )
            raw2 = await self._call_openai(client, fix_prompt)
            result = _parse_json(raw2)

        if result is None:
            logger.error(
                "Could not parse LLM response for '%s' / '%s'. Using default score.",
                job_title,
                candidate_name,
            )
            result = _default_score()

        # Validate/coerce fields
        return _coerce(result)

    async def _call_openai(self, client: Any, user_content: str) -> str:
        response = await client.chat.completions.create(
            model=self.config.openai_model,
            max_tokens=1024,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        )
        return response.choices[0].message.content or ""

    async def close(self) -> None:
        if self._client:
            await self._client.close()
            self._client = None


# ------------------------------------------------------------------ #
# Helpers                                                               #
# ------------------------------------------------------------------ #

def _parse_json(text: str) -> dict | None:
    text = text.strip()
    # Strip markdown fences if present
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # Try to find JSON object within the text
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return None


def _default_score() -> dict:
    return {
        "score": 0,
        "years_relevant": 0.0,
        "recommendation": "No",
        "strengths": [],
        "gaps": ["Unable to score – LLM response parse failure"],
        "summary": "Scoring failed due to LLM response parsing error.",
    }


def _coerce(result: dict) -> dict:
    """Ensure all required fields exist with correct types."""
    def _list_of_str(val: Any) -> list[str]:
        if isinstance(val, list):
            return [str(v) for v in val]
        if isinstance(val, str):
            return [val] if val else []
        return []

    valid_recs = {"Strong Yes", "Yes", "Maybe", "No"}
    rec = str(result.get("recommendation", "No")).strip()
    if rec not in valid_recs:
        rec = "Maybe"

    return {
        "score": max(0, min(100, int(result.get("score", 0) or 0))),
        "years_relevant": float(result.get("years_relevant", 0.0) or 0.0),
        "recommendation": rec,
        "strengths": _list_of_str(result.get("strengths", [])),
        "gaps": _list_of_str(result.get("gaps", [])),
        "summary": str(result.get("summary", "")).strip(),
    }

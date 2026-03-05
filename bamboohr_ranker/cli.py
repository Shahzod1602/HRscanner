"""
CLI entry point.

Usage:
    rank_all_jobs [OPTIONS]

Options:
    --start-page    INT   Page to begin fetching from (default 1)
    --max-pages     INT   Max pages to fetch per resource (all if omitted)
    --output-dir    PATH  Directory for report files (default: reports/)
    --reset         FLAG  Clear checkpoint and start fresh
    --log-level     STR   Logging verbosity: DEBUG|INFO|WARNING (default INFO)
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

import click


def _configure_logging(level: str) -> None:
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )
    # Quieten noisy libraries
    for noisy in ("httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@click.command(name="rank_all_jobs")
@click.option("--start-page", default=1, show_default=True, type=int, help="First page to fetch.")
@click.option("--max-pages", default=None, type=int, help="Max pages per resource (omit = all).")
@click.option("--output-dir", default=None, help="Output directory for reports.")
@click.option("--reset", is_flag=True, default=False, help="Reset checkpoint and re-score everything.")
@click.option("--log-level", default="INFO", show_default=True, help="Logging level.")
def cli(
    start_page: int,
    max_pages: int | None,
    output_dir: str | None,
    reset: bool,
    log_level: str,
) -> None:
    """Rank all BambooHR job candidates and generate reports."""
    _configure_logging(log_level)

    # Lazy import so env validation happens after logging is set up
    from dotenv import load_dotenv  # type: ignore
    load_dotenv()

    from .config import get_config
    config = get_config()

    if output_dir:
        config.output_dir = output_dir

    from .engine import RankingEngine
    engine = RankingEngine(config)

    if reset:
        engine.checkpoint.reset()
        click.echo("Checkpoint cleared. Starting fresh.")

    click.echo(
        f"Starting rank_all_jobs  subdomain={config.bamboohr_subdomain}  "
        f"start_page={start_page}  max_pages={max_pages or 'all'}  "
        f"output={config.output_dir}"
    )

    asyncio.run(engine.run(start_page=start_page, max_pages=max_pages))


# ------------------------------------------------------------------ #
# Optional FastAPI server                                               #
# ------------------------------------------------------------------ #

def create_app():  # type: ignore
    """
    Optional minimal FastAPI server.

    Import and run with:
        uvicorn bamboohr_ranker.cli:create_app --factory --port 8080

    Endpoints:
        POST /run     – start a ranking run (non-blocking, returns task_id)
        GET  /status  – returns progress info from the checkpoint
    """
    try:
        from fastapi import FastAPI  # type: ignore
        from fastapi.responses import JSONResponse  # type: ignore
    except ImportError:
        raise ImportError("Install fastapi and uvicorn: pip install fastapi uvicorn")

    import threading
    import uuid

    from dotenv import load_dotenv  # type: ignore
    load_dotenv()

    from .config import get_config
    from .engine import RankingEngine

    app = FastAPI(title="BambooHR Ranker")
    _tasks: dict[str, dict] = {}

    @app.post("/run")
    async def run_ranking(start_page: int = 1, max_pages: int | None = None):
        task_id = str(uuid.uuid4())
        _tasks[task_id] = {"status": "started", "task_id": task_id}

        def _worker():
            config = get_config()
            engine = RankingEngine(config)
            try:
                asyncio.run(engine.run(start_page=start_page, max_pages=max_pages))
                _tasks[task_id]["status"] = "completed"
                _tasks[task_id]["done"] = engine.checkpoint.done_count()
            except Exception as exc:
                _tasks[task_id]["status"] = "error"
                _tasks[task_id]["error"] = str(exc)

        threading.Thread(target=_worker, daemon=True).start()
        return JSONResponse({"task_id": task_id, "status": "started"})

    @app.get("/status")
    async def status():
        from .checkpoint import Checkpoint
        config = get_config()
        cp = Checkpoint(config.checkpoint_path)
        return JSONResponse(
            {
                "processed_applications": cp.done_count(),
                "tasks": _tasks,
            }
        )

    return app


if __name__ == "__main__":
    cli()

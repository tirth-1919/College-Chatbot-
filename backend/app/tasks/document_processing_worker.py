"""Isolated child process for one durable PDF/OCR document attempt."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import threading
import uuid

logger = logging.getLogger("college_chatbot.document_processing_worker")


def _watch_parent(parent_pid: int, stop: threading.Event) -> None:
    while not stop.wait(0.25):
        if os.getppid() != parent_pid:
            try:
                os.killpg(os.getpgrp(), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                os._exit(1)
            return


async def _process(request: dict[str, str]) -> dict[str, object]:
    from app.services.document_service import document_service

    return await document_service.execute_document_processing(
        document_id=uuid.UUID(request["document_id"]),
        college_id=uuid.UUID(request["college_id"]),
        lease_token=request["lease_token"],
    )


def main() -> int:
    request = json.load(sys.stdin)
    parent_pid = os.getppid()
    stop_watchdog = threading.Event()
    watchdog = None
    if os.name != "nt":
        watchdog = threading.Thread(
            target=_watch_parent,
            args=(parent_pid, stop_watchdog),
            name="document-parent-watchdog",
            daemon=True,
        )
        watchdog.start()
    try:
        result = asyncio.run(_process(request))
        json.dump(result, sys.stdout, ensure_ascii=False)
        sys.stdout.flush()
        return 0
    except Exception:
        logger.exception("Isolated document processing failed")
        return 1
    finally:
        stop_watchdog.set()
        if watchdog is not None:
            watchdog.join(timeout=1)


if __name__ == "__main__":
    raise SystemExit(main())

"""Run a fenced document-processing attempt behind a hard process boundary."""

from __future__ import annotations

import asyncio
import functools
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
import uuid

from app.core.config import settings
from app.services.process_control import ProcessTreeGuard, process_creation_options


class DocumentProcessingTimeout(TimeoutError):
    """The isolated PDF/OCR attempt exceeded its wall-clock budget."""


class DocumentProcessingCancelled(RuntimeError):
    """The isolated attempt was stopped after its lease was lost."""


class DocumentProcessingWorkerError(RuntimeError):
    """The isolated document worker exited without a valid result."""


def _build_worker_command() -> list[str]:
    return [
        sys.executable,
        "-m",
        "app.tasks.document_processing_worker",
    ]


def _terminate_process_tree(guard: ProcessTreeGuard) -> None:
    guard.terminate()


def _run_document_processing(
    document_id: uuid.UUID,
    college_id: uuid.UUID,
    lease_token: str,
    cancellation_event: threading.Event,
    timeout_seconds: float,
) -> dict[str, Any]:
    if cancellation_event.is_set():
        raise DocumentProcessingCancelled("Document lease ownership was lost")
    if timeout_seconds <= 0:
        raise ValueError("Document processing timeout must be greater than zero")

    request = json.dumps({
        "document_id": str(document_id),
        "college_id": str(college_id),
        "lease_token": lease_token,
    })
    process: subprocess.Popen[bytes] | None = None
    guard: ProcessTreeGuard | None = None
    stdout = b""
    stderr = b""
    try:
        process = subprocess.Popen(
            _build_worker_command(),
            cwd=Path(__file__).resolve().parents[2],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            **process_creation_options(),
        )
        try:
            guard = ProcessTreeGuard(process)
        except BaseException:
            process.kill()
            process.wait(timeout=5)
            raise
        deadline = time.monotonic() + timeout_seconds
        request_pending: bytes | None = request.encode("utf-8")
        while True:
            if cancellation_event.is_set():
                _terminate_process_tree(guard)
                raise DocumentProcessingCancelled(
                    "Document lease ownership was lost"
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_process_tree(guard)
                raise DocumentProcessingTimeout(
                    f"PDF/OCR processing exceeded {timeout_seconds:g} seconds"
                )
            try:
                stdout, stderr = process.communicate(
                    input=request_pending,
                    timeout=min(0.1, remaining),
                )
                request_pending = None
                break
            except subprocess.TimeoutExpired as exc:
                request_pending = None
                stdout = exc.output or stdout
                stderr = exc.stderr or stderr
    except BaseException:
        if guard is not None and process is not None and process.poll() is None:
            _terminate_process_tree(guard)
        raise
    finally:
        if guard is not None:
            guard.close()
        if process is not None:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None and not stream.closed:
                    stream.close()

    if cancellation_event.is_set():
        raise DocumentProcessingCancelled("Document lease ownership was lost")
    if process is None or process.returncode != 0:
        error_detail = stderr.decode("utf-8", errors="replace")[-4000:].strip()
        raise DocumentProcessingWorkerError(
            f"Document worker exited with code "
            f"{process.returncode if process is not None else 'not-started'}"
            + (f": {error_detail}" if error_detail else "")
        )
    try:
        result = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DocumentProcessingWorkerError(
            "Document worker returned invalid result data"
        ) from exc
    if not isinstance(result, dict):
        raise DocumentProcessingWorkerError(
            "Document worker result must be a JSON object"
        )
    return result


async def execute_document_processing_in_subprocess(
    document_id: uuid.UUID,
    college_id: uuid.UUID,
    lease_token: str,
    cancellation_event: threading.Event,
) -> dict[str, Any]:
    """Run the entire DB/PDF/OCR attempt outside Celery's solo process."""
    loop = asyncio.get_running_loop()
    worker = loop.run_in_executor(
        None,
        functools.partial(
            _run_document_processing,
            document_id,
            college_id,
            lease_token,
            cancellation_event,
            settings.PDF_PROCESSING_TIMEOUT_SECONDS,
        ),
    )
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        cancellation_event.set()
        try:
            await asyncio.shield(worker)
        except DocumentProcessingCancelled:
            pass
        except Exception as exc:
            raise RuntimeError(
                "Could not finish terminating the fenced document worker"
            ) from exc
        raise

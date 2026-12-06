import asyncio
import ctypes
import subprocess
import sys
import threading
import time
import uuid
from ctypes import wintypes
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import fitz
import pytest

from app.services import document_processing_runner as runner
from app.services.document_processing_runner import (
    DocumentProcessingCancelled,
    DocumentProcessingTimeout,
    _run_document_processing,
    execute_document_processing_in_subprocess,
)
from app.services.process_control import ProcessTreeGuard, process_creation_options
from app.services import process_control
from app.services.ocr_service import ocr_engine
from app.services.pdf_processor import pdf_processor
from app import worker_service
from app.tasks import document_tasks
from app.tasks.execution_context import set_lease_lost_event


def _install_sleeper(monkeypatch, tmp_path):
    marker = tmp_path / "child-started"
    script = tmp_path / "sleeping_worker.py"
    script.write_text(
        "import pathlib, os, sys, time\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    processes = []
    original_popen = subprocess.Popen

    def build_command():
        return [sys.executable, str(script), str(marker)]

    def tracked_popen(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(runner, "_build_worker_command", build_command)
    monkeypatch.setattr(runner.subprocess, "Popen", tracked_popen)
    return marker, processes


def test_long_running_pdf_worker_times_out_and_closes_process_resources(
    monkeypatch, tmp_path
):
    marker, processes = _install_sleeper(monkeypatch, tmp_path)

    with pytest.raises(DocumentProcessingTimeout, match="exceeded"):
        _run_document_processing(
            uuid.uuid4(),
            uuid.uuid4(),
            "lease-token",
            threading.Event(),
            timeout_seconds=2,
        )

    assert marker.is_file()
    assert processes and processes[0].poll() is not None
    assert all(
        stream is None or stream.closed
        for stream in (processes[0].stdin, processes[0].stdout, processes[0].stderr)
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object behavior")
def test_windows_job_object_terminates_parent_and_descendant(tmp_path):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    parent_script = tmp_path / "spawn_descendant.py"
    go_file = tmp_path / "spawn-descendant"
    child_pid_file = tmp_path / "descendant-pid"
    parent_script.write_text(
        "import pathlib, subprocess, sys, time\n"
        "go = pathlib.Path(sys.argv[1])\n"
        "while not go.exists(): time.sleep(0.01)\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "pathlib.Path(sys.argv[2]).write_text(str(child.pid))\n"
        "time.sleep(120)\n",
        encoding="utf-8",
    )
    parent = subprocess.Popen(
        [sys.executable, str(parent_script), str(go_file), str(child_pid_file)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **process_creation_options(),
    )
    guard = None
    child_handle = None
    try:
        guard = ProcessTreeGuard(parent)
        go_file.write_text("start", encoding="ascii")
        deadline = time.monotonic() + 5
        while not child_pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert child_pid_file.exists(), "parent did not report its descendant PID"

        child_pid = int(child_pid_file.read_text(encoding="ascii"))
        child_handle = kernel32.OpenProcess(0x00100000, False, child_pid)
        assert child_handle, ctypes.WinError(ctypes.get_last_error())

        guard.terminate(grace_seconds=0.1)

        assert parent.poll() is not None
        assert kernel32.WaitForSingleObject(child_handle, 5000) == 0
        guard.close()
        guard.close()
        assert guard._job_handle is None
    finally:
        if guard is not None:
            try:
                guard.terminate(grace_seconds=0.1)
            except OSError:
                if parent.poll() is None:
                    parent.kill()
                    parent.wait(timeout=5)
        elif parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
        if child_handle:
            if kernel32.WaitForSingleObject(child_handle, 0) != 0:
                kernel32.TerminateProcess(child_handle, 1)
                kernel32.WaitForSingleObject(child_handle, 5000)
            kernel32.CloseHandle(child_handle)


def test_job_handle_close_failure_is_reported_and_can_be_retried(monkeypatch):
    guard = object.__new__(ProcessTreeGuard)
    guard._job_handle = wintypes.HANDLE(0x1234)
    close_handle = Mock(side_effect=[0, 1])
    monkeypatch.setattr(
        process_control,
        "_windows_kernel32",
        lambda: SimpleNamespace(CloseHandle=close_handle),
    )
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)
    monkeypatch.setattr(
        ctypes, "WinError", lambda code: OSError(code, "close failed"), raising=False
    )

    with pytest.raises(OSError, match="close failed"):
        guard.close()

    assert guard._job_handle.value == 0x1234
    guard.close()
    guard.close()
    assert guard._job_handle is None
    assert close_handle.call_count == 2


@pytest.mark.skipif(
    sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8,
    reason="64-bit Windows handle representation",
)
def test_windows_job_object_handle_preserves_64_bit_value(monkeypatch):
    handle_value = 0x1234567887654321
    kernel32 = SimpleNamespace(
        CreateJobObjectW=Mock(return_value=handle_value),
        SetInformationJobObject=Mock(return_value=1),
        AssignProcessToJobObject=Mock(return_value=1),
    )
    monkeypatch.setattr(process_control, "_windows_kernel32", lambda: kernel32)
    guard = object.__new__(ProcessTreeGuard)
    guard.process = SimpleNamespace(_handle=0x1234567887654322)
    guard._job_handle = None

    guard._assign_windows_job()

    assert guard._job_handle.value == handle_value


@pytest.mark.asyncio
async def test_lease_loss_terminates_pdf_worker_before_returning(monkeypatch, tmp_path):
    marker, processes = _install_sleeper(monkeypatch, tmp_path)
    cancellation = threading.Event()
    monkeypatch.setattr(document_tasks, "LEASE_RENEW_SECONDS", 0.01)

    async def expired_lease(*_args):
        while not marker.exists():
            await asyncio.sleep(0.01)
        return False

    monkeypatch.setattr(document_tasks, "renew_job_lease", expired_lease)
    document_id, college_id = uuid.uuid4(), uuid.uuid4()
    work = execute_document_processing_in_subprocess(
        document_id, college_id, "lease-token", cancellation
    )

    with pytest.raises(RuntimeError, match="lease ownership was lost"):
        await document_tasks.run_with_renewable_lease(
            work,
            "documents",
            document_id,
            college_id,
            "lease-token",
            cancellation,
        )

    assert cancellation.is_set()
    assert processes and processes[0].poll() is not None
    assert all(
        stream is None or stream.closed
        for stream in (processes[0].stdin, processes[0].stdout, processes[0].stderr)
    )


@pytest.mark.asyncio
async def test_cancelled_async_wait_finishes_subprocess_cleanup(monkeypatch, tmp_path):
    marker, processes = _install_sleeper(monkeypatch, tmp_path)
    cancellation = threading.Event()
    monkeypatch.setattr(runner.settings, "PDF_PROCESSING_TIMEOUT_SECONDS", 30)
    work = asyncio.create_task(execute_document_processing_in_subprocess(
        uuid.uuid4(), uuid.uuid4(), "lease-token", cancellation
    ))
    for _ in range(200):
        if marker.exists():
            break
        await asyncio.sleep(0.01)
    assert marker.exists()

    work.cancel()
    with pytest.raises(asyncio.CancelledError):
        await work

    assert cancellation.is_set()
    assert processes and processes[0].poll() is not None
    assert all(
        stream is None or stream.closed
        for stream in (processes[0].stdin, processes[0].stdout, processes[0].stderr)
    )


def test_successful_child_returns_durable_processing_result(monkeypatch, tmp_path):
    script = tmp_path / "successful_worker.py"
    script.write_text(
        "import json, sys\n"
        "json.dump({'success': True, 'total_pages': 1}, sys.stdout)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        runner,
        "_build_worker_command",
        lambda: [sys.executable, str(script)],
    )

    result = _run_document_processing(
        uuid.uuid4(),
        uuid.uuid4(),
        "lease-token",
        threading.Event(),
        timeout_seconds=5,
    )

    assert result == {"success": True, "total_pages": 1}


def test_normal_pdf_and_ocr_processing_still_succeeds(monkeypatch):
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "A normal PDF contains enough readable text for reliable processing.")
    pdf_bytes = document.tobytes()
    document.close()

    result = pdf_processor.process_pdf(pdf_bytes, "normal.pdf")

    assert result["total_pages"] == 1
    assert "reliable processing" in result["pages"][0].extracted_text
    assert result["pages"][0].ocr_applied is False

    scanned = fitz.open()
    scanned.new_page()
    scanned_bytes = scanned.tobytes()
    scanned.close()
    monkeypatch.setattr(
        ocr_engine,
        "process_pixmap",
        lambda _pixmap: {
            "text": "OCR recovered enough useful text from this scanned page.",
            "confidence": 92.0,
            "word_count": 9,
            "error": None,
        },
    )
    ocr_result = pdf_processor.process_pdf(scanned_bytes, "scanned.pdf")

    assert ocr_result["ocr_applied"] is True
    assert ocr_result["pages"][0].ocr_applied is True
    assert "OCR recovered" in ocr_result["pages"][0].extracted_text


def test_pdf_timeout_uses_celery_retry_without_terminal_failure(monkeypatch):
    from app.services.document_processing_runner import DocumentProcessingTimeout
    from app.tasks.document_tasks import process_pdf_document_task

    document_id, college_id = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setattr(document_tasks.settings, "ENVIRONMENT", "development")
    run_async_calls = 0

    class RetryScheduled(Exception):
        pass

    def run_async(coro):
        nonlocal run_async_calls
        run_async_calls += 1
        if run_async_calls == 1:
            coro.close()
            return "document-lease"
        return asyncio.run(coro)

    def retry(exc, countdown):
        assert isinstance(exc, DocumentProcessingTimeout)
        assert countdown == 15
        raise RetryScheduled()

    with (
        patch("app.tasks.document_tasks.run_async", side_effect=run_async),
        patch("app.tasks.document_tasks.claim_document", new=AsyncMock(return_value="document-lease")),
        patch("app.tasks.document_tasks.release_document_lease", new=AsyncMock(return_value=True)),
        patch(
            "app.tasks.document_tasks.execute_document_processing_in_subprocess",
            new=AsyncMock(side_effect=DocumentProcessingTimeout("PDF/OCR timeout")),
        ),
        patch("app.tasks.document_tasks._run_mark_failed_sync") as mark_failed,
        patch.object(process_pdf_document_task, "retry", side_effect=retry),
    ):
        with pytest.raises(RetryScheduled):
            process_pdf_document_task.run(str(document_id), str(college_id))

    mark_failed.assert_not_called()


def test_pdf_task_uses_late_ack_and_worker_loss_redelivery():
    from app.tasks.document_tasks import process_pdf_document_task

    assert process_pdf_document_task.acks_late is True
    assert process_pdf_document_task.reject_on_worker_lost is True


def test_run_async_waits_for_lease_cancellation_cleanup():
    cancellation = threading.Event()
    started = threading.Event()
    cleaned = threading.Event()

    async def work():
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            await asyncio.sleep(0.05)
            cleaned.set()

    def lose_lease():
        assert started.wait(timeout=2)
        cancellation.set()

    setter = threading.Thread(target=lose_lease)
    setter.start()
    set_lease_lost_event(cancellation)
    try:
        with pytest.raises(RuntimeError, match="lease ownership was lost"):
            document_tasks.run_async(work())
        setter.join(timeout=2)
        assert cleaned.is_set()
    finally:
        set_lease_lost_event(None)


def test_worker_launch_keeps_solo_pool_but_isolates_pdf_timeout(monkeypatch):
    fake_process = type(
        "FakeProcess",
        (),
        {"poll": lambda self: None},
    )()
    monkeypatch.setattr(worker_service, "_worker_process", None)
    monkeypatch.setattr(worker_service, "_worker_process_guard", None)
    monkeypatch.setattr(
        worker_service, "ProcessTreeGuard", lambda _process: object()
    )
    with patch.object(worker_service.subprocess, "Popen", return_value=fake_process) as popen:
        assert worker_service._start_worker() is True

    assert "--pool=solo" in popen.call_args.args[0]
    assert "--concurrency=1" in popen.call_args.args[0]
    assert (
        "start_new_session" in popen.call_args.kwargs
        or "creationflags" in popen.call_args.kwargs
    )


def test_worker_supervisor_restarts_interrupted_solo_worker(monkeypatch):
    statuses = iter(["EXITED", "STOPPED", "RUNNING"])
    starts = []

    monkeypatch.setattr(worker_service, "_shutdown_requested", False)
    monkeypatch.setattr(
        worker_service, "_process_status", lambda: next(statuses)
    )

    async def no_wait(_delay):
        return None

    def restart():
        starts.append(True)
        monkeypatch.setattr(worker_service, "_shutdown_requested", True)
        return True

    monkeypatch.setattr(worker_service.asyncio, "sleep", no_wait)
    monkeypatch.setattr(worker_service, "_start_worker", restart)

    asyncio.run(worker_service._supervise_worker())

    assert starts == [True]


@pytest.mark.asyncio
async def test_worker_health_uses_http_503_when_child_is_unhealthy(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    monkeypatch.setattr(worker_service.settings, "SEPARATE_WORKER_ENABLED", True)
    monkeypatch.setattr(worker_service, "_process_status", lambda: "EXITED")
    monkeypatch.setattr(
        worker_service, "get_celery_health", lambda: {"redis": "CONNECTED"}
    )

    async with AsyncClient(
        transport=ASGITransport(app=worker_service.app), base_url="http://test"
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 503
    assert response.json()["status"] == "UNHEALTHY"

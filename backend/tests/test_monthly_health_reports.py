import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import fitz
import pytest

from app.services.email_transport import EmailAttachment, SMTPEmailTransport
from app.services.monthly_health_report_service import (
    collect_monthly_health_metrics,
    previous_month_window,
    render_monthly_health_report_pdf,
)
from app.tasks import monthly_health_report_tasks


def test_previous_month_window_handles_year_boundary():
    start, end = previous_month_window(
        datetime(2026, 1, 15, 11, 0, tzinfo=timezone.utc)
    )
    assert start == datetime(2025, 12, 1, tzinfo=timezone.utc)
    assert end == datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_monthly_metrics_are_tenant_and_period_scoped():
    college_id = uuid4()
    gaps = MagicMock()
    gaps.all.return_value = [
        SimpleNamespace(question_text="How do I apply?", occurrences=3)
    ]
    feedback = MagicMock()
    feedback.one.return_value = SimpleNamespace(positive=3, negative=1)
    rag = MagicMock()
    rag.one.return_value = SimpleNamespace(answers=4, grounded=3)
    async def stream_questions():
        for question in ["How can I apply for admission?", "What is the fee?"]:
            yield question

    session = SimpleNamespace(
        stream_scalars=AsyncMock(return_value=stream_questions()),
        execute=AsyncMock(side_effect=[gaps, feedback, rag]),
    )
    period_start = datetime(2026, 5, 1, tzinfo=timezone.utc)
    period_end = datetime(2026, 6, 1, tzinfo=timezone.utc)

    metrics = await collect_monthly_health_metrics(
        session, college_id, period_start, period_end
    )

    assert metrics["total_questions"] == 2
    assert metrics["popular_intents"]
    assert metrics["unanswered_questions"] == [
        {"question": "How do I apply?", "occurrences": 3}
    ]
    assert metrics["satisfaction_score"] == 4.0
    assert metrics["rag_grounded_rate"] == 75.0
    assert metrics["rag_health_status"] == "GREEN"
    all_queries = [
        session.stream_scalars.await_args.args[0],
        *(query_call.args[0] for query_call in session.execute.await_args_list),
    ]
    for query in all_queries:
        sql = str(query)
        assert "college_id" in sql
        assert "created_at" in sql


def test_monthly_report_pdf_contains_health_metrics():
    pdf_bytes = render_monthly_health_report_pdf(
        "Example College",
        datetime(2026, 5, 1, tzinfo=timezone.utc),
        datetime(2026, 6, 1, tzinfo=timezone.utc),
        {
            "total_questions": 12,
            "popular_intents": [{"intent": "ADMISSION", "count": 8}],
            "unanswered_questions": [
                {"question": "How do I apply?", "occurrences": 3}
            ],
            "positive_feedback_count": 3,
            "negative_feedback_count": 1,
            "satisfaction_score": 4.0,
            "rag_grounded_answers": 9,
            "rag_total_answers": 12,
            "rag_grounded_rate": 75.0,
            "rag_health_status": "GREEN",
        },
    )

    assert pdf_bytes.startswith(b"%PDF")
    with fitz.open(stream=pdf_bytes, filetype="pdf") as document:
        text = "\n".join(page.get_text() for page in document)
    assert "Example College" in text
    assert "12" in text
    assert "GREEN" in text
    assert "not answer correctness" in text


def test_smtp_transport_attaches_monthly_pdf(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def ehlo(self):
            pass

        def send_message(self, message):
            sent["message"] = message
            return {}

    monkeypatch.setattr("app.services.email_transport.smtplib.SMTP", FakeSMTP)
    transport = SMTPEmailTransport(
        host="localhost",
        port=25,
        from_email="reports@example.test",
        username=None,
        password=None,
        starttls=False,
        timeout=1,
    )

    transport._send_sync(
        "admin@example.test",
        "Monthly report",
        "Attached.",
        [EmailAttachment("health.pdf", "application/pdf", b"%PDF-test")],
    )

    attachment = list(sent["message"].iter_attachments())[0]
    assert attachment.get_filename() == "health.pdf"
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_payload(decode=True) == b"%PDF-test"


@pytest.mark.asyncio
async def test_smtp_transport_delivers_attachment_to_isolated_loopback_relay():
    captured_messages = []

    async def handle_smtp_client(reader, writer):
        writer.write(b"220 isolated test relay\r\n")
        await writer.drain()
        while line := await reader.readline():
            command = line.upper()
            if command.startswith((b"EHLO ", b"HELO ")):
                writer.write(b"250-isolated-test\r\n250 SIZE 1000000\r\n")
            elif command.startswith((b"MAIL FROM:", b"RCPT TO:")):
                writer.write(b"250 accepted\r\n")
            elif command == b"DATA\r\n":
                writer.write(b"354 end with dot\r\n")
                await writer.drain()
                message = bytearray()
                while data_line := await reader.readline():
                    if data_line == b".\r\n":
                        break
                    message.extend(data_line[1:] if data_line.startswith(b"..") else data_line)
                captured_messages.append(bytes(message))
                writer.write(b"250 queued\r\n")
            elif command == b"QUIT\r\n":
                writer.write(b"221 bye\r\n")
                await writer.drain()
                break
            else:
                writer.write(b"250 ok\r\n")
            await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle_smtp_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    transport = SMTPEmailTransport(
        host="127.0.0.1",
        port=port,
        from_email="reports@example.test",
        username=None,
        password=None,
        starttls=False,
        timeout=2,
    )
    try:
        await transport.send_email(
            "admin@example.test",
            "Monthly report",
            "Attached.",
            [EmailAttachment("health.pdf", "application/pdf", b"%PDF-local-test")],
        )
    finally:
        server.close()
        await server.wait_closed()

    assert len(captured_messages) == 1
    message = BytesParser(policy=policy.default).parsebytes(captured_messages[0])
    assert message["To"] == "admin@example.test"
    assert message["Subject"] == "Monthly report"
    assert message.get_body(preferencelist=("plain",)).get_content().strip() == "Attached."
    attachment = list(message.iter_attachments())[0]
    assert attachment.get_filename() == "health.pdf"
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_payload(decode=True) == b"%PDF-local-test"


def _session_context(session):
    @asynccontextmanager
    async def context(**_kwargs):
        yield session

    return context


@pytest.mark.asyncio
async def test_monthly_task_sends_one_attachment_only_to_opted_in_tenant_admin(
    monkeypatch,
):
    college_id = uuid4()
    lock_result = MagicMock()
    lock_result.scalar_one.return_value = True
    admins_result = MagicMock()
    admins_result.all.return_value = [
        ("admin@example.edu", {"email_notifications": True}),
        ("opted-out@example.edu", {"email_notifications": False}),
    ]
    dedup_result = MagicMock()
    dedup_result.scalar_one_or_none.return_value = None
    session = SimpleNamespace(
        execute=AsyncMock(side_effect=[lock_result, admins_result, dedup_result]),
        get=AsyncMock(
            return_value=SimpleNamespace(
                name="Example College", status="APPROVED", is_active=True
            )
        ),
    )
    notification_sender = SimpleNamespace(
        send_notification=AsyncMock(
            return_value=SimpleNamespace(delivery_status="SENT")
        )
    )
    monkeypatch.setattr(
        monthly_health_report_tasks, "tenant_session", _session_context(session)
    )
    monkeypatch.setattr(
        monthly_health_report_tasks,
        "collect_monthly_health_metrics",
        AsyncMock(
            return_value={
                "total_questions": 10,
                "popular_intents": [],
                "unanswered_questions": [],
                "positive_feedback_count": 0,
                "negative_feedback_count": 0,
                "satisfaction_score": None,
                "rag_grounded_answers": 0,
                "rag_total_answers": 0,
                "rag_grounded_rate": None,
                "rag_health_status": "NO_DATA",
            }
        ),
    )
    monkeypatch.setattr(
        monthly_health_report_tasks,
        "render_monthly_health_report_pdf",
        MagicMock(return_value=b"%PDF-report"),
    )
    monkeypatch.setattr(
        monthly_health_report_tasks,
        "NotificationService",
        MagicMock(return_value=notification_sender),
    )

    sent, failed = await monthly_health_report_tasks._deliver_college_report(
        college_id,
        datetime(2026, 5, 1, tzinfo=timezone.utc),
        datetime(2026, 6, 1, tzinfo=timezone.utc),
    )

    assert (sent, failed) == (1, False)
    notification_sender.send_notification.assert_awaited_once()
    args = notification_sender.send_notification.await_args.kwargs
    assert args["recipient_email"] == "admin@example.edu"
    assert args["college_id"] == college_id
    assert args["attachments"][0].filename == "college-health-report-2026-05.pdf"
    assert args["attachments"][0].content == b"%PDF-report"

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.logging import setup_logging
from app.middleware.access_log_middleware import AccessLogMiddleware


def test_access_log_omits_query_string(capsys):
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)

    @app.get("/documents")
    async def documents():
        return {"ok": True}

    setup_logging()
    response = TestClient(app).get(
        "/documents?token=private&query=student-question"
    )

    assert response.status_code == 200
    output = capsys.readouterr().out
    access_lines = [line for line in output.splitlines() if "[BACKEND]" in line]
    assert len(access_lines) == 1
    assert "/documents" in access_lines[0]
    assert "token=private" not in output
    assert "student-question" not in output

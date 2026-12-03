from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware.access_log_middleware import AccessLogMiddleware


def test_access_log_omits_query_string(capsys):
    app = FastAPI()
    app.add_middleware(AccessLogMiddleware)

    @app.get("/documents")
    async def documents():
        return {"ok": True}

    response = TestClient(app).get("/documents?token=private&query=student-question")

    assert response.status_code == 200
    output = capsys.readouterr().out
    assert "/documents" in output
    assert "token=private" not in output
    assert "student-question" not in output

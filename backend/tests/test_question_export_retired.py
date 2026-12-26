"""Regression: question exports must exclude retired questions.

The UI's "Copy all questions" action already filters retired questions, but the
markdown/TXT export endpoint used to return every question in the analysis,
including retired ones. This test drives the real API routes (question answered
NO -> retired) and asserts the export stays in sync with the visible open queue.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app

MELODY = (
    "Build a music learning application for beginners who want to learn guitar and keyboard. "
    "Students should be able to browse lessons, watch or listen to lesson media, save their favourite "
    "lessons, track their daily practice sessions and see their learning progress. Teachers should be "
    "able to upload lessons and organize them by instrument and difficulty level. The application "
    "should work well on mobile devices."
)


def test_question_exports_omit_retired_questions() -> None:
    with TestClient(app) as client:
        created = client.post(
            "/api/requests",
            json={"title": "Export retired question probe", "client_name": "Synthetic Client", "text": MELODY},
        )
        assert created.status_code == 201, created.text
        request_id = created.json()["id"]
        analysed = client.post(f"/api/requests/{request_id}/analyze")
        assert analysed.status_code == 200, analysed.text
        analysis = analysed.json()
        target = next(q for q in analysis["questions"] if "live classes" in q["text"].lower())
        active = next(q for q in analysis["questions"] if "offline practice" in q["text"].lower())

        retired = client.patch(f"/api/requests/{request_id}/questions/{target['id']}", json={"answer": "No"})
        assert retired.status_code == 200, retired.text
        assert retired.json()["status"] == "retired"

        for fmt in ("md", "txt"):
            exported = client.get(f"/api/requests/{request_id}/export?format={fmt}&scope=questions")
            assert exported.status_code == 200, exported.text
            text = exported.text
            assert target["text"] not in text
            assert "live classes" not in text.lower()
            assert active["text"] in text
            assert "Clarification questions" in text

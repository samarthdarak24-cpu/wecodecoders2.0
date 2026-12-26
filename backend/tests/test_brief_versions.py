"""Brief edits are append-only versions that can be compared side by side."""

from fastapi.testclient import TestClient

from app.database import init_db
from app.main import app
from tests.test_studio_integration import _create_project

init_db()


def test_brief_saves_create_immutable_versions():
    with TestClient(app) as client:
        request_id = _create_project(client, title="Brief versions")
        brief = client.get(f"/api/requests/{request_id}/brief").json()
        first_version = brief["version"]
        content = dict(brief["content"])
        key = next(iter(content))
        content[key] = f"{content[key]}\nReviewed by QA." 

        saved = client.patch(f"/api/requests/{request_id}/brief", json={"content": content})
        assert saved.status_code == 200, saved.text
        assert saved.json()["version"] == first_version + 1

        versions = client.get(f"/api/requests/{request_id}/brief/versions").json()
        assert [item["version"] for item in versions][-2:] == [first_version, first_version + 1]

        old = client.get(f"/api/requests/{request_id}/brief/versions/{first_version}").json()
        assert old["content"][key] != content[key], "older versions must stay immutable"

        # Saving identical content again does not create another version.
        again = client.patch(f"/api/requests/{request_id}/brief", json={"content": content}).json()
        assert again["version"] == first_version + 1

        missing = client.get(f"/api/requests/{request_id}/brief/versions/9999")
        assert missing.status_code == 404


def test_brief_save_rejects_stale_base_version_with_conflict():
    """WS-008: two editors on the same version -> the second save gets 409."""
    with TestClient(app) as client:
        request_id = _create_project(client, title="Concurrent brief edits")
        brief = client.get(f"/api/requests/{request_id}/brief").json()
        base = brief["version"]
        first_content = dict(brief["content"])
        key = next(iter(first_content))
        first_content[key] = f"{first_content[key]}\nEdit A."
        second_content = dict(brief["content"])
        second_content[key] = f"{second_content[key]}\nEdit B."

        first = client.patch(
            f"/api/requests/{request_id}/brief",
            json={"content": first_content, "base_version": base},
        )
        assert first.status_code == 200, first.text
        assert first.json()["version"] == base + 1

        stale = client.patch(
            f"/api/requests/{request_id}/brief",
            json={"content": second_content, "base_version": base},
        )
        assert stale.status_code == 409, stale.text
        assert "changed since version" in stale.json()["detail"].lower()
        assert str(base + 1) in stale.json()["detail"]
        # The stale edit did not create a version or overwrite edit A.
        latest = client.get(f"/api/requests/{request_id}/brief").json()
        assert latest["version"] == base + 1
        assert "Edit A." in latest["content"][key]
        assert "Edit B." not in latest["content"][key]

        # Retrying with the fresh base version succeeds as the next version.
        retried = client.patch(
            f"/api/requests/{request_id}/brief",
            json={"content": second_content, "base_version": latest["version"]},
        )
        assert retried.status_code == 200, retried.text
        assert retried.json()["version"] == base + 2


def test_simultaneous_brief_saves_serialize_and_never_duplicate_versions():
    """The process-local brief-save lock: two real concurrent editors on the
    same base version produce exactly one new version and one 409 conflict."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    with TestClient(app) as client:
        request_id = _create_project(client, title="Simultaneous brief saves")
        brief = client.get(f"/api/requests/{request_id}/brief").json()
        base = brief["version"]
        key = next(iter(brief["content"]))
        barrier = threading.Barrier(2)

        def _save(tag: str) -> tuple[int, dict]:
            with TestClient(app) as worker:
                content = dict(brief["content"])
                content[key] = f"{content[key]}\nSimultaneous edit {tag}."
                barrier.wait(timeout=10)
                response = worker.patch(
                    f"/api/requests/{request_id}/brief",
                    json={"content": content, "base_version": base},
                )
                return response.status_code, response.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_save, ("A", "B")))

        codes = sorted(code for code, _body in results)
        assert codes == [200, 409], results
        conflict = next(body for code, body in results if code == 409)
        assert "changed since version" in conflict["detail"].lower()

        versions = client.get(f"/api/requests/{request_id}/brief/versions").json()
        numbers = [item["version"] for item in versions]
        assert len(numbers) == len(set(numbers)), numbers
        assert max(numbers) == base + 1
        latest = client.get(f"/api/requests/{request_id}/brief").json()
        assert latest["version"] == base + 1
        assert latest["content"][key].count("Simultaneous edit") == 1


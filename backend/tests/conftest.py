import os

# Tests use an isolated SQLite file, never the workspace database.
import tempfile

_TEST_DB_DIR = tempfile.mkdtemp(prefix="briefready-tests-")
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_TEST_DB_DIR, 'briefready-test.db')}"

# CI / normal test runs stay deterministic and free. Set BRIEFREADY_TEST_OLLAMA=1
# to exercise the real local Ollama gateway manually.
if os.environ.get("BRIEFREADY_TEST_OLLAMA") != "1":
    # Force, not setdefault: optional plugins may initialise settings before
    # conftest runs, and CI must never spend minutes waiting on a local model.
    os.environ["LLM_PROVIDER"] = "none"
    os.environ["LLM_API_KEY"] = ""
    os.environ["LLM_BASE_URL"] = ""

# Tests must never see (or call) real provider credentials from a developer's
# backend/.env. Empty env vars take priority over the dotenv file.
for _provider_key in ("OPENAI_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY"):
    os.environ[_provider_key] = ""

import pytest


@pytest.fixture(autouse=True)
def legacy_owner_access_context():
    """Legacy Round 2 tests call the API as a single pre-auth workspace owner.

    Round 3 protects every API route. The existing Round 2 tests are about the
    request-to-brief workflow and Project Studio, not authentication, so they run
    as an in-memory owner context bound to the ``test-workspace`` id. No database
    connection is held by this context (owner checks never need overrides).

    Security tests opt out by deleting the dependency override (see
    ``tests/test_security_round3.py``) and registering/logging in for real.
    """
    from app.main import app
    from app import models
    from app.services import auth
    from app.services.auth import AccessContext, get_access_context

    owner = models.User(id="test-owner", email="test-owner@test.local", name="You", status="active")
    workspace = models.Workspace(id="test-workspace", name="Test Workspace", slug="test-workspace", owner_id="test-owner")
    membership = models.WorkspaceMembership(
        id="test-owner-membership", workspace_id="test-workspace", user_id="test-owner", role="owner", status="active"
    )
    context = AccessContext(
        user=owner, session=None, workspace=workspace, membership=membership, auth_method="test", db=None
    )

    def _override():
        auth.set_current_actor("You")
        return context

    app.dependency_overrides[get_access_context] = _override
    yield
    app.dependency_overrides.pop(get_access_context, None)

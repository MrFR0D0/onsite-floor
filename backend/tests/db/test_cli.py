"""The first start of the service, from an empty database to a working administrator, on a real PostgreSQL."""

import re

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from onsite_floor.app import create_app
from onsite_floor.cli import main
from onsite_floor.core.settings import Settings
from tests.db.helpers import as_application, run_alembic, temporary_database

pytestmark = pytest.mark.db


def _password_shown(capsys: pytest.CaptureFixture[str]) -> str:
    """Take the password from what the command printed."""
    output = capsys.readouterr().out
    shown = re.search(r"^Password: (\S+)$", output, re.MULTILINE)
    assert shown is not None, output
    return shown[1]


@pytest.mark.usefixtures("restore_logging")
def test_the_first_start_of_the_service(database_settings: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    """Migrations, `create-admin`, sign-in, a new password, a forgotten password: the whole path as a person goes it.

    Nothing is replaced here, not even the hashing, and the role comes from the real migration. Only the migrations
    run as the owner of the database; the commands and the service have the rights of the service.
    """
    working_url = database_settings.database_url.get_secret_value()
    with temporary_database(working_url, "onsite_floor_first_start") as url:
        settings = database_settings.model_copy(update={"database_url": SecretStr(as_application(url))})

        assert main(["create-admin"], settings) == 1, "without the migrations the command must fail"
        assert "alembic upgrade head" in capsys.readouterr().err, "and say what to do"

        run_alembic(url, "upgrade", "head")
        assert main(["create-admin"], settings) == 0
        temporary = _password_shown(capsys)
        assert main(["create-admin"], settings) == 0, "a second run must be fine"
        assert "already" in capsys.readouterr().out

        with TestClient(create_app(settings), base_url="https://testserver") as client:
            login = client.post("/api/auth/login", json={"login": "admin", "password": temporary})
            assert login.json()["data"]["must_change_password"] is True, login.text
            changed = client.post(
                "/api/auth/change-password",
                json={"current_password": temporary, "new_password": "chosen by the admin"},
                headers={"X-CSRF-Token": login.json()["data"]["csrf_token"]},
            )
            assert changed.status_code == 204, changed.text

            capsys.readouterr()
            assert main(["reset-password", "admin"], settings) == 0
            again = _password_shown(capsys)
            assert client.get("/api/auth/me").status_code == 401, "the reset must end the session"
            assert client.post("/api/auth/login", json={"login": "admin", "password": again}).status_code == 200

        assert main(["reset-password", "nobody"], settings) == 1
        assert "User was not found" in capsys.readouterr().err

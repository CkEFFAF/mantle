"""The source is a disposable per-connection schema, never an operator's legacy database."""

from pathlib import Path
from typing import Any

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.importer import octopus
from mantle.importer.recipes import Archive
from mantle.ops.admin import run_admin

_FIXTURE = """
    CREATE TEMP TABLE users(id int);
    CREATE TEMP TABLE threads(thread_id text, title text, created_at int, user_id int);
    CREATE TEMP TABLE thread_messages(thread_id text, seq int, message_id text, role text, created_at int, message_json text);
    CREATE TEMP TABLE agents(agent_id text, name text, template_name text, system_prompt text, created_at int, user_id int);
    CREATE TEMP TABLE devices(id int, name text, platform text, owner_user_id int, revoked_at int, created_at int);
    INSERT INTO users VALUES (7),(8);
    INSERT INTO threads VALUES ('a','Plan',1711000000,7),('b','Private',1711000000,8);
    INSERT INTO thread_messages VALUES
      ('a',1,'one','user',1711000000,'{"content":"I prefer short reports."}'),
      ('a',2,'two','assistant',1711000001,'{"content":[{"text":"password=example-hidden"}]}'),
      ('a',3,'three','system',1711000002,'{"content":"Private"}'),
      ('b',1,'four','user',1711000003,'{"content":"Private"}');
    INSERT INTO agents VALUES ('c','Developer','coding','Keep the tests small',1711000000,7),
      ('d','Private','coding','Private',1711000000,8);
    INSERT INTO devices VALUES (1,'Laptop','linux',7,NULL,1711000000),(2,'Private','linux',8,NULL,1711000000),
      (3,'Private','linux',7,1711000001,1711000000);
"""


@pytest.mark.integration
def test_octopus_account_snapshot(
    migrated_database: DatabaseUrls,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    real_connect = psycopg.connect
    for attr in ("_OWNER", "_HISTORY", "_AGENTS", "_DEVICES"):
        monkeypatch.setattr(octopus, attr, getattr(octopus, attr).replace("public.", "pg_temp."))

    def fixture_connect(dsn: str, **kwargs: Any) -> Any:
        assert dsn == "example-hidden"
        assert "default_transaction_read_only=on" in kwargs["options"]
        connection = real_connect(psycopg_url(migrated_database.admin), **kwargs)
        connection.execute("SET TRANSACTION READ WRITE")
        connection.execute(_FIXTURE)
        connection.commit()
        return connection

    async def unused(_url: str) -> bool:
        pytest.fail("The export must be independent of the Mantle database")

    monkeypatch.setattr(psycopg, "connect", fixture_connect)
    monkeypatch.setenv("MANTLE_OCTOPUS_DSN", "example-hidden")
    destination = tmp_path / "export.jsonl"

    def run(owner: int) -> int:
        return run_admin(
            unused,
            ["import", "octopus", "--user-id", str(owner), "--output", str(destination)],
            octopus_export=octopus.export_octopus,
        )

    assert run(9) == 1 and not destination.exists()
    assert run(7) == 0
    text = destination.read_text(encoding="utf8")
    assert "Private" not in text and "example-hidden" not in text and "[redacted]" in text
    assert run(8) == 1 and destination.read_text(encoding="utf8") == text
    events = capsys.readouterr()
    assert "example-hidden" not in events.out + events.err
    archive = Archive(destination, SystemClock().now())
    chat, agent, device = list(archive.parse())
    assert archive.recipe == "octopus" and chat.original_id == "a"
    assert [m.original_id for m in chat.messages] == ["one", "two"]
    assert chat.messages[0].text == "I prefer short reports."
    assert (
        agent.kind == "document" and "coding" in agent.text and "Keep the tests small" in agent.text
    )
    assert device.kind == "document" and "Re-enroll" in device.text and "Laptop" in device.text

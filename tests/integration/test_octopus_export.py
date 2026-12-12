"""The source is a disposable per-connection schema, never an operator's legacy database."""

import hashlib
import json
from pathlib import Path
from typing import Any

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.importer import octopus, octopus_memory
from mantle.importer.recipes import Archive
from mantle.ops.admin import run_admin
from mantle.substrate.imports_protocol import ImportErrorCode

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


_ATOMS_FIXTURE = """
    ALTER TABLE agents ADD COLUMN is_shared integer NOT NULL DEFAULT 0, ADD COLUMN config_json text;
    ALTER TABLE threads ADD COLUMN agent_id text DEFAULT 'Bot-A';
    CREATE TEMP TABLE raw_events(namespace text, thread_id text);
    INSERT INTO raw_events VALUES ('agent_bot_a','a'),('agent_d','b');
    INSERT INTO agents(agent_id,user_id,name,created_at,is_shared)
      VALUES ('Bot-A',7,'Writer',1711000000,0),('team',7,'Shared',1711000000,1);
    CREATE TEMP TABLE atoms(namespace text,id text,entity_id text DEFAULT 'e',
      candidate_id text DEFAULT 'q',assertion text,
      occurred_at timestamptz DEFAULT '2025-01-01 00:00:00Z',
      created_at timestamptz DEFAULT '2025-02-01 00:00:00Z',deprecated_at timestamptz,superseded_by text);
    CREATE TEMP TABLE candidates(namespace text,id text,candidate_type text,
        status text DEFAULT 'promoted',extractor_version text DEFAULT 'manual/v1',
        decided_by text DEFAULT 'user',assertion text DEFAULT 'I prefer weekly notes.');
    CREATE TEMP TABLE journal(namespace text,target_atom_id text,target_entity_id text DEFAULT 'e',
      target_candidate_id text DEFAULT 'q',actor text DEFAULT 'user',action text,
      timestamp timestamptz DEFAULT '2025-02-01 00:00:00Z',before jsonb,after jsonb);
    INSERT INTO atoms(namespace,id,assertion) VALUES
      ('agent_bot_a','a','I prefer weekly notes.'),
      ('agent_bot_a','b','Use metric units.'),
      ('agent_bot_a','c','This is automatic.'),
      ('agent_bot_a','d','Unverified correction.'),
      ('agent_bot_a','f','Changed after the fact.'),
      ('agent_bot_a','g','token=example-hidden'),
      ('agent_bot_a','h',repeat('a',4001)),
      ('agent_bot_a','i','A conflicting journal.'),
      ('agent_bot_a','j','Shared identifier.'),
      ('agent_c','a','Distinguish namespaces.'),
      ('agent_d','j','Private'),('agent_team','x','Shared secret');
    INSERT INTO atoms(namespace,id,assertion,deprecated_at,superseded_by) VALUES
      ('agent_bot_a','old','Private','2025-01-01 00:00:00Z',NULL),
      ('agent_bot_a','old2','Private',NULL,'b');
    INSERT INTO candidates(namespace,id,candidate_type) VALUES ('agent_bot_a','q','Preference'),('agent_c','q','Decision');
    INSERT INTO journal(namespace,target_atom_id,action,before,after,actor) VALUES
      ('agent_bot_a','a','create',NULL,'{"assertion":"I prefer weekly notes."}','user'),
      ('agent_bot_a','b','user_edit','{"atom_id":"old2"}',
       '{"atom_id":"b","assertion":"Use metric units."}','user'),
      ('agent_bot_a','c','create',NULL,'{"assertion":"This is automatic."}','auto'),
      ('agent_bot_a','d','user_edit',NULL,'{"assertion":"Unverified correction."}','user'),
      ('agent_bot_a','f','create',NULL,'{"assertion":"Original."}','user'),
      ('agent_bot_a','i','create',NULL,'{"assertion":"A conflicting journal."}','user'),
      ('agent_bot_a','i','create',NULL,'{"assertion":"A conflicting journal."}','auto'),
      ('agent_d','j','create',NULL,'{"assertion":"Shared identifier."}','user');
"""


@pytest.fixture
def legacy_source(migrated_database: DatabaseUrls, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    real = psycopg.connect
    calls: list[str] = []
    for attr in ("_OWNER", "_HISTORY", "_AGENTS", "_DEVICES"):
        monkeypatch.setattr(octopus, attr, getattr(octopus, attr).replace("public.", "pg_temp."))
    monkeypatch.setattr(
        octopus_memory, "_NAMESPACES", octopus_memory._NAMESPACES.replace("public.", "pg_temp.")
    )
    monkeypatch.setattr(
        octopus_memory, "_ATOMS", octopus_memory._ATOMS.replace("octop_memory.", "pg_temp.")
    )

    monkeypatch.setattr(
        octopus_memory, "_LINKS", octopus_memory._LINKS.replace("octop_memory.", "pg_temp.")
    )
    monkeypatch.setattr(
        octopus_memory, "_OWNED_LINKS", octopus_memory._OWNED_LINKS.replace("public.", "pg_temp.")
    )

    def connect(dsn: str, **kwargs: Any) -> Any:
        if dsn not in (
            "primary",
            "other",
            "broken",
            "ambiguous",
            "example-hidden",
            "dedicated",
            "mixed",
            "unlinked",
            "missing-candidate",
            "unicode",
        ):
            return real(dsn, **kwargs)
        assert "default_transaction_read_only=on" in kwargs["options"]
        calls.append(dsn)
        conn = real(psycopg_url(migrated_database.admin), **kwargs)
        with conn.transaction():
            conn.execute("SET TRANSACTION READ WRITE")
            conn.execute(_FIXTURE)
            conn.execute(_ATOMS_FIXTURE)
            if dsn == "ambiguous":
                conn.execute("INSERT INTO agents(agent_id,user_id) VALUES ('bot_a',8)")
            if dsn == "dedicated":
                conn.execute(
                    "UPDATE agents SET config_json=%s WHERE agent_id='Bot-A'",
                    (
                        json.dumps(
                            {"memory": {"backend": {"type": "postgres", "dsn": "example-hidden"}}}
                        ),
                    ),
                )
            if dsn == "mixed":
                conn.execute("INSERT INTO raw_events VALUES ('agent_bot_a','b')")
            if dsn == "unlinked":
                conn.execute("DELETE FROM raw_events")
            if dsn == "unicode":
                conn.execute("INSERT INTO agents(agent_id,user_id) VALUES ('K',8)")
            if dsn == "missing-candidate":
                conn.execute("DELETE FROM candidates")
            if dsn == "other":
                conn.execute("UPDATE atoms SET assertion='From independent store.' WHERE id='c'")
                conn.execute("DROP TABLE agents")
            if dsn == "broken":
                conn.execute("DROP TABLE journal")
        return conn

    monkeypatch.setattr(psycopg, "connect", connect)
    return calls


@pytest.mark.integration
def test_memory_report(
    legacy_source: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def unused(_url: str) -> bool:
        pytest.fail("No target connection")

    bundle, report = tmp_path / "legacy.jsonl", tmp_path / "review.json"
    monkeypatch.setenv("MANTLE_OCTOPUS_DSN", "example-hidden")
    args = [
        "import",
        "octopus",
        "--user-id",
        "7",
        "--output",
        str(bundle),
        "--memory-source",
        "shared",
        "--report",
        str(report),
    ]
    assert run_admin(unused, args, octopus_export=octopus.export_octopus) == 0
    assert legacy_source == ["example-hidden"]
    raw = bundle.read_bytes()
    assert not any(
        word in raw
        for word in (b"Private", b"Shared secret", b"example-hidden", b"handwritten", b"confirmed")
    )
    assert (
        b"weekly notes" not in report.read_bytes() and b"example-hidden" not in report.read_bytes()
    )
    receipt = json.loads(report.read_bytes())
    assert receipt["source_sha256"] == hashlib.sha256(raw).hexdigest()
    assert [
        receipt[k]
        for k in (
            "conversations",
            "messages",
            "documents",
            "namespaces",
            "shared_skipped",
            "redacted",
            "invalid",
        )
    ] == [1, 2, 4, 2, 1, 1, 1]
    entities = [x for x in Archive(bundle, SystemClock().now()).parse() if x.kind == "memory"]
    assert len(entities) == len({row.original_id for row in entities}) == receipt["memories"] == 8
    assert entities[0].at.month == 1 and entities[1].at.month == 2
    assert entities[0].fact_kind == "preference" and entities[-1].fact_kind == "decision"
    assert receipt["manual"] == [
        {
            "original_id": item.original_id,
            "action": action,
            "content_sha256": hashlib.sha256(item.text.encode()).hexdigest(),
        }
        for item, action in zip(entities[:2], ["create", "user_edit"], strict=True)
    ]
    assert run_admin(unused, args, octopus_export=octopus.export_octopus) == 1
    assert bundle.read_bytes() == raw
    captured = capsys.readouterr()
    assert "example-hidden" not in captured.out + captured.err


@pytest.mark.integration
def test_separate_storage(legacy_source: list[str], tmp_path: Path) -> None:
    bundle, report = tmp_path / "legacy.jsonl", tmp_path / "review.json"
    octopus.export_octopus(
        "dedicated",
        7,
        bundle,
        memory_source="separate",
        memory_dsn="other",
        agents=("Bot-A",),
        report=report,
    )
    assert legacy_source == ["dedicated", "other"]
    assert json.loads(report.read_bytes())["memories"] == 7
    assert b"From independent store." in bundle.read_bytes()
    assert b"Distinguish namespaces" not in bundle.read_bytes()


@pytest.mark.integration
def test_bad_namespaces_and_incomplete_exports(legacy_source: list[str], tmp_path: Path) -> None:
    bundle, report = tmp_path / "legacy.jsonl", tmp_path / "review.json"
    for dsn, agents in [
        ("ambiguous", ()),
        ("unicode", ()),
        ("dedicated", ("Bot-A",)),
        ("primary", ("team",)),
        ("primary", ("d",)),
        ("primary", ("c", "c")),
        ("primary", ("unknown",)),
    ]:
        with pytest.raises(ImportErrorCode):
            octopus.export_octopus(
                dsn, 7, bundle, memory_source="shared", agents=agents, report=report
            )
        assert not bundle.exists() and not report.exists()
    with pytest.raises(psycopg.errors.UndefinedTable):
        octopus.export_octopus("broken", 7, bundle, memory_source="shared", report=report)
    assert not bundle.exists() and not report.exists()
    report.write_text("do not overwrite", encoding="utf8")
    with pytest.raises(FileExistsError):
        octopus.export_octopus("primary", 7, bundle, memory_source="shared", report=report)
    assert report.read_text(encoding="utf8") == "do not overwrite" and not bundle.exists()


@pytest.mark.integration
def test_unrelated_database_or_missing_manual_evidence(
    legacy_source: list[str], tmp_path: Path
) -> None:
    target, report = tmp_path / "test.jsonl", tmp_path / "test.json"
    for control, source in (
        ("primary", "other"),
        ("dedicated", "unlinked"),
        ("dedicated", "mixed"),
    ):
        with pytest.raises(ImportErrorCode):
            octopus.export_octopus(
                control,
                7,
                target,
                memory_source="separate",
                memory_dsn=source,
                agents=("Bot-A",),
                report=report,
            )
        assert not target.exists() and not report.exists()
    octopus.export_octopus("missing-candidate", 7, target, memory_source="shared", report=report)
    assert [x["action"] for x in json.loads(report.read_bytes())["manual"]] == ["user_edit"]

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, inspect, text

from churchclips.core.database import (
    Base,
    alembic_config,
    make_engine,
    make_session_factory,
    upgrade_database,
)
from churchclips.core.models import CandidateRow, UploadRow
from churchclips.core.settings import Settings
from tests.board_fixture import add_run, make_sermon


def test_upgrade_creates_database_at_head(settings: Settings) -> None:
    upgrade_database(settings)
    assert settings.paths.database_path.is_file()

    engine = make_engine(settings)
    try:
        assert "alembic_version" in inspect(engine).get_table_names()
        with engine.connect() as conn:
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0014"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
    finally:
        engine.dispose()


def test_upgrade_is_idempotent(settings: Settings) -> None:
    upgrade_database(settings)
    upgrade_database(settings)


def test_alembic_cli_config_uses_app_settings(tmp_path: Path) -> None:
    """`uv run alembic ...` from the repo root reads the same settings as the app."""
    repo_ini = Path(__file__).parents[1] / "alembic.ini"
    (tmp_path / "churchclips.toml").write_text('[paths]\ndata_dir = "fresh"\n', encoding="utf-8")
    command.upgrade(Config(repo_ini), "head")
    assert (tmp_path / "fresh" / "churchclips.db").is_file()


def test_caption_fixes_get_the_range_the_clip_has_when_upgrading(settings: Settings) -> None:
    upgrade_database(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    try:
        with sessions.begin() as session:
            clips = [(i, i + 3, None, "proposed") for i in range(5)]
            found, nudged, cleared, untouched, one_end = add_run(
                session, make_sermon(session), clips
            ).candidates
            for c in (found, nudged, one_end):
                c.caption_words = ["Grace", "abounds."]
            nudged.edited_start_index, nudged.edited_end_index = 2, 6
            one_end.edited_end_index = 9
            cleared.caption_words = ["Grace"]
            session.flush()
            cleared.caption_words = None  # stored as JSON null, not as an empty cell
            ids = [c.id for c in (found, nudged, cleared, untouched, one_end)]
        command.downgrade(alembic_config(settings), "0008")
        assert "caption_range" not in {c["name"] for c in inspect(engine).get_columns("candidates")}
        upgrade_database(settings)
        with sessions() as session:
            rows = [session.get(CandidateRow, i) for i in ids]
            assert [r.caption_range for r in rows if r] == [[0, 3], [2, 6], None, None, [4, 9]]
            assert rows[0] and rows[0].caption_words == ["Grace", "abounds."]
    finally:
        engine.dispose()


def candidate_rows(conn: Connection) -> list[dict[str, object]]:
    """Every value as SQLite stores it, with its storage type."""
    names = [r.name for r in conn.execute(text("PRAGMA table_info(candidates)"))]
    cells = ", ".join(f'"{n}", typeof("{n}") AS "{n} type"' for n in names)
    rows = conn.execute(text(f"SELECT {cells} FROM candidates ORDER BY id"))
    return [dict(r) for r in rows.mappings()]


def candidate_columns(conn: Connection) -> dict[str, tuple[object, ...]]:
    rows = conn.execute(text("PRAGMA table_info(candidates)"))
    return {r.name: (r.type, r.notnull, r.dflt_value, r.pk) for r in rows}


def candidate_links(conn: Connection) -> list[tuple[object, ...]]:
    return [tuple(r) for r in conn.execute(text("PRAGMA foreign_key_list(candidates)"))]


def counts_ids(conn: Connection) -> bool:
    """Whether SQLite promises never to give a removed clip's id to a new one."""
    made = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = 'candidates'")).scalar()
    return "AUTOINCREMENT" in str(made)


def test_clips_survive_the_upgrade_to_lasting_ids_and_back(settings: Settings) -> None:
    upgrade_database(settings, "0009")
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    values = {
        "INTEGER": [3, 0, None],
        "FLOAT": [1.1, 1234.5678901234567, None],
        "BOOLEAN": [1, 0, None],
        "JSON": ['{"a": ["\u00e9", 1.5]}', "null", None],
    }
    try:
        with sessions.begin() as session:
            run_id = add_run(session, make_sermon(session), []).id
        with engine.begin() as conn:
            old_columns, old_links = candidate_columns(conn), candidate_links(conn)
            for n, clip_id in enumerate((2, 5, 41)):  # with gaps, as after a removed sermon
                row: dict[str, object] = {}
                for name, (kind, required, _, _) in old_columns.items():
                    default = [f"{name} 'quoted'\n", "", None]
                    value = values.get(str(kind), default)[n]
                    row[name] = values.get(str(kind), default)[0] if required else value
                row |= {"id": clip_id, "run_id": run_id}
                names = ", ".join(f'"{k}"' for k in row)
                marks = ", ".join(f":{k}" for k in row)
                conn.execute(text(f"INSERT INTO candidates ({names}) VALUES ({marks})"), row)
            old_rows = candidate_rows(conn)
            assert not counts_ids(conn)
            # an earlier try that was cut off leaves its half-filled copy
            conn.execute(text("CREATE TABLE _alembic_tmp_candidates (id INTEGER)"))

        upgrade_database(settings)
        with engine.connect() as conn:
            new = {"made_by": "finder", "made_by type": "text", "reread": None}
            new["reread type"] = "null"
            kept = set(old_rows[0]) | set(new)  # 0011 adds more columns, tested on their own
            assert [{k: v for k, v in r.items() if k in kept} for r in candidate_rows(conn)] == [
                r | new for r in old_rows
            ]
            columns = candidate_columns(conn)
            assert {k: v for k, v in columns.items() if k in old_columns} == old_columns
            assert {"made_by", "reread"} <= set(columns) - set(old_columns)
            assert candidate_links(conn) == old_links
            assert counts_ids(conn)
            assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
            tables = inspect(conn).get_table_names()
            assert not [t for t in tables if t.startswith("_alembic_tmp")]
        with sessions.begin() as session:  # the highest id from before the upgrade counts too
            session.delete(session.get(CandidateRow, 41))
            session.flush()
            row = session.get(CandidateRow, 2)
            assert row is not None
            later = CandidateRow(
                run_id=run_id, start_index=1, end_index=2, text="", kind="", idea="", why="",
                title="", flags=[],
            )  # fmt: skip
            session.add(later)
            session.flush()
            assert later.id == 42
            session.delete(later)

        command.downgrade(alembic_config(settings), "0009")
        with engine.connect() as conn:
            assert candidate_rows(conn) == old_rows[:2]
            assert candidate_columns(conn) == old_columns
            assert candidate_links(conn) == old_links
            assert not counts_ids(conn)

        upgrade_database(settings)
        with engine.begin() as conn:  # clips still go with their run
            conn.execute(text("DELETE FROM runs"))
            assert candidate_rows(conn) == []
    finally:
        engine.dispose()


def test_the_clips_table_is_the_same_migrated_or_made_from_the_model(
    settings: Settings, tmp_path: Path
) -> None:
    """A later migration that rebuilds this table must ask for the lasting ids again: they
    aren't read back from the old table."""
    upgrade_database(settings)
    migrated = make_engine(settings)
    modeled = create_engine(f"sqlite:///{(tmp_path / 'model.db').as_posix()}")
    try:
        Base.metadata.create_all(modeled)
        with migrated.connect() as a, modeled.connect() as b:
            assert candidate_columns(a) == candidate_columns(b)
            assert candidate_links(a) == candidate_links(b)
            assert counts_ids(a) and counts_ids(b)
    finally:
        migrated.dispose()
        modeled.dispose()


def table_rows(conn: Connection, table: str) -> list[tuple[object, ...]]:
    return [tuple(r) for r in conn.execute(text(f"SELECT * FROM {table} ORDER BY id"))]


def table_shape(conn: Connection, table: str) -> tuple[object, ...]:
    # By name: the order differs between a migrated table and one made from the model.
    columns = sorted(tuple(r)[1:] for r in conn.execute(text(f"PRAGMA table_info({table})")))
    links = sorted(tuple(r)[2:] for r in conn.execute(text(f"PRAGMA foreign_key_list({table})")))
    indexes = sorted((r.name, r.unique) for r in conn.execute(text(f"PRAGMA index_list({table})")))
    return columns, links, indexes


def keeps_ids(conn: Connection, table: str) -> bool:
    made = conn.execute(text("SELECT sql FROM sqlite_master WHERE name = :t"), {"t": table})
    return "AUTOINCREMENT" in str(made.scalar())


ALL_TABLES = ("sermons", "transcripts", "sentences", "runs", "sermon_maps", "candidates")


def test_sermons_and_runs_keep_every_row_through_lasting_ids_and_back(
    settings: Settings,
) -> None:
    upgrade_database(settings, "0010")
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    newer = ("show_captions", "show_title")  # from 0014: only there while the rows are written
    try:
        with engine.begin() as conn:
            for name in newer:
                conn.execute(text(f"ALTER TABLE candidates ADD COLUMN {name} BOOLEAN"))
        with sessions.begin() as session:
            first = make_sermon(session)
            add_run(session, first, [(4, 9, 1, "approved")])
            add_run(session, first, [(5, 9, None, "rejected")], status="failed")
            second = make_sermon(session, file_hash="ef" * 32)
            add_run(session, second, [(27, 32, 2, "proposed")])
        with engine.begin() as conn:
            for name in newer:
                conn.execute(text(f"ALTER TABLE candidates DROP COLUMN {name}"))
        with engine.connect() as conn:
            before = {t: (table_rows(conn, t), table_shape(conn, t)) for t in ALL_TABLES}
            assert not keeps_ids(conn, "sermons") and not keeps_ids(conn, "runs")

        upgrade_database(settings)
        with engine.connect() as conn:
            for t in ALL_TABLES:
                rows, shape = before[t]
                width = len(rows[0]) if rows else 0  # new columns come last
                assert [r[:width] for r in table_rows(conn, t)] == rows, t
                assert all(v is None for r in table_rows(conn, t) for v in r[width:]), t
                skip = 1 if t in ("sermons", "candidates") else 0  # these gain columns in 0011
                assert table_shape(conn, t)[skip:] == shape[skip:], t
            assert keeps_ids(conn, "sermons") and keeps_ids(conn, "runs")
            assert keeps_ids(conn, "candidates")
            assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
            tables = inspect(conn).get_table_names()
            assert not [t for t in tables if t.startswith("_alembic_tmp")]

        command.downgrade(alembic_config(settings), "0010")
        with engine.connect() as conn:
            for t in ALL_TABLES:
                rows, shape = before[t]
                assert table_rows(conn, t) == rows, t
                assert table_shape(conn, t)[:2] == shape[:2], t
        upgrade_database(settings)
    finally:
        engine.dispose()


def test_a_removed_sermons_or_runs_id_is_never_given_again(settings: Settings) -> None:
    upgrade_database(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    try:
        with sessions.begin() as session:
            sermon = make_sermon(session)
            run = add_run(session, sermon, [(4, 9, 1, "approved")])
            old_sermon, old_run = sermon.id, run.id
        with engine.begin() as conn:  # removing a sermon takes its runs and clips with it
            conn.execute(text("DELETE FROM sermons"))
            assert conn.execute(text("SELECT count(*) FROM runs")).scalar() == 0
            assert conn.execute(text("SELECT count(*) FROM candidates")).scalar() == 0
        with sessions.begin() as session:
            sermon = make_sermon(session)
            run = add_run(session, sermon, [])
            assert sermon.id > old_sermon and run.id > old_run
    finally:
        engine.dispose()


def test_the_tables_are_the_same_migrated_or_made_from_the_model(
    settings: Settings, tmp_path: Path
) -> None:
    upgrade_database(settings)
    migrated = make_engine(settings)
    modeled = create_engine(f"sqlite:///{(tmp_path / 'model.db').as_posix()}")
    try:
        Base.metadata.create_all(modeled)
        with migrated.connect() as a, modeled.connect() as b:
            for t in ("sermons", "runs", "candidates"):
                assert keeps_ids(a, t) and keeps_ids(b, t), t
                assert table_shape(a, t)[:2] == table_shape(b, t)[:2], t
    finally:
        migrated.dispose()
        modeled.dispose()


def test_uploads_come_and_go_with_the_upgrade(settings: Settings) -> None:
    upgrade_database(settings, "0011")
    engine = make_engine(settings)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO sermons (title, source_path, file_hash, file_size, created_at)"
                    " VALUES ('A', 'a.mp4', 'aa', 1, '2026-01-01')"
                )
            )
            before = [tuple(r) for r in conn.execute(text("SELECT * FROM sermons"))]
        upgrade_database(settings)
        assert "uploads" in inspect(engine).get_table_names()
        command.downgrade(alembic_config(settings), "0011")
        assert "uploads" not in inspect(engine).get_table_names()
        with engine.connect() as conn:
            assert [tuple(r) for r in conn.execute(text("SELECT * FROM sermons"))] == before
    finally:
        engine.dispose()


def test_an_upload_record_goes_with_its_clip_and_its_id_is_not_reused(settings: Settings) -> None:
    def record(session, sermon_id: int, clip_id: int | None) -> int:  # type: ignore[no-untyped-def]
        row = UploadRow(
            kind="clip", sermon_id=sermon_id, candidate_id=clip_id, channel_id="UC1",
            channel_title="Church", title="T", description="", visibility="private",
            made_for_kids=False, file_name="a.mp4", file_size=5_000_000_000,
            file_mtime_ns=1_800_000_000_123_456_789, status="waiting",
        )  # fmt: skip
        session.add(row)
        session.flush()
        return row.id

    upgrade_database(settings)
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    try:
        with sessions.begin() as session:
            sermon = make_sermon(session)
            run = add_run(session, sermon, [(0, 3, 1, "approved")])
            first = record(session, sermon.id, run.candidates[0].id)
            session.delete(run.candidates[0])
            session.flush()
            session.expire_all()
            assert session.get(UploadRow, first) is None
            second = record(session, sermon.id, None)
            assert second > first
            session.delete(run)
            session.flush()
            session.delete(sermon)
            session.flush()
            session.expire_all()
            assert session.get(UploadRow, second) is None
    finally:
        engine.dispose()

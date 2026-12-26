"""SQLite schema, sessions and migrations."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Connection,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[str]: JSON}


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    default_language: Mapped[str] = mapped_column(String(35), default="en-US")
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[str] = mapped_column(String(32), default=now_iso)
    updated_at: Mapped[str] = mapped_column(String(32), default=now_iso, onupdate=now_iso)


class VoiceProfile(Base):
    """A stable voice identity. `id` is ours; `provider_voice_id` is Google's."""

    __tablename__ = "voice_profiles"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(40))
    provider_voice_id: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20), default="prebuilt")  # prebuilt | designed
    language: Mapped[str] = mapped_column(String(35))
    additional_languages: Mapped[list[str]] = mapped_column(default=list)
    accent: Mapped[str] = mapped_column(String(200), default="")
    character_description: Mapped[str] = mapped_column(Text, default="")
    default_style: Mapped[str] = mapped_column(Text, default="")
    default_pace: Mapped[str] = mapped_column(String(10), default="normal")
    tags: Mapped[list[str]] = mapped_column(default=list)
    favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    sample_path: Mapped[str | None] = mapped_column(String(400), default=None)
    created_at: Mapped[str] = mapped_column(String(32), default=now_iso)
    updated_at: Mapped[str] = mapped_column(String(32), default=now_iso, onupdate=now_iso)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # single | batch
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    overwrite: Mapped[bool] = mapped_column(Boolean, default=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    heartbeat: Mapped[float] = mapped_column(Float, default=0.0)
    runs: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[str] = mapped_column(String(32), default=now_iso)
    started_at: Mapped[str | None] = mapped_column(String(32), default=None)
    finished_at: Mapped[str | None] = mapped_column(String(32), default=None)
    scenes: Mapped[list[JobScene]] = relationship(
        back_populates="job", cascade="all, delete-orphan", order_by="JobScene.position"
    )


class JobScene(Base):
    """One scene inside one job: the resolved request plus its outcome."""

    __tablename__ = "job_scenes"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    scene_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    request: Mapped[dict[str, Any]]
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    audio_id: Mapped[str | None] = mapped_column(String(64), default=None)
    job: Mapped[Job] = relationship(back_populates="scenes")
    __table_args__ = (UniqueConstraint("job_id", "scene_id"),)


class AudioScene(Base):
    """The current successful output of a project scene."""

    __tablename__ = "audio_scenes"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    scene_id: Mapped[str] = mapped_column(String(64))
    position: Mapped[int] = mapped_column(Integer, default=0)
    fingerprint: Mapped[str] = mapped_column(String(64))
    filename: Mapped[str] = mapped_column(String(120))
    transcript: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(35))
    voice_id: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(120))
    duration_seconds: Mapped[float] = mapped_column(Float)
    file_size_bytes: Mapped[int] = mapped_column(Integer)
    meta: Mapped[dict[str, Any]]
    created_at: Mapped[str] = mapped_column(String(32), default=now_iso)
    __table_args__ = (
        UniqueConstraint("project_id", "scene_id"),
        Index("ux_audio_filename", "project_id", "filename", unique=True),
        Index("ix_audio_created", "created_at"),
    )


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class SoundNote(Base):
    """A description of a file in the sound effects or music folder."""

    __tablename__ = "sound_notes"
    kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    name: Mapped[str] = mapped_column(String(500), primary_key=True)
    description: Mapped[str] = mapped_column(Text)


# Each entry upgrades the schema by one version. Never edit a released entry;
# append a new one (for example an ALTER TABLE) instead.
MIGRATIONS: list[Callable[[Connection], None]] = [
    lambda conn: Base.metadata.create_all(conn),
    lambda conn: SoundNote.__table__.create(conn, checkfirst=True),
]


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            f"sqlite:///{path}", connect_args={"timeout": 30, "check_same_thread": False}
        )

        @event.listens_for(self.engine, "connect")
        def _connect(dbapi_conn, _record) -> None:
            dbapi_conn.isolation_level = None  # SQLAlchemy's begin event below owns BEGIN
            dbapi_conn.execute("PRAGMA journal_mode=WAL")
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        @event.listens_for(self.engine, "begin")
        def _begin(conn) -> None:
            # Taking the write lock up front makes check-then-insert sequences
            # atomic across the server and CLI processes. Transactions are short:
            # no session is ever held during a provider call.
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        self._sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.migrate()

    def migrate(self) -> None:
        with self.engine.begin() as conn:
            version = conn.exec_driver_sql("PRAGMA user_version").scalar_one()
            if version > len(MIGRATIONS):
                raise RuntimeError(
                    f"Database schema v{version} is newer than this version of AI Voice Studio."
                )
            for number, step in enumerate(MIGRATIONS[version:], version + 1):
                step(conn)
                conn.exec_driver_sql(f"PRAGMA user_version = {number}")

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self._sessions.begin() as session:
            yield session

    def close(self) -> None:
        self.engine.dispose()

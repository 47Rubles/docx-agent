"""Local-first project persistence. Stores validated AST and immutable DOCX artifacts.

This storage is single-user/local only; it does not provide authorization.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from src.models.ast_schema import DocumentAST


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


@dataclass(frozen=True)
class Project:
    id: str
    title: str
    prompt: str
    provider: str
    model: str
    created_at: str
    updated_at: str
    version: int


class ProjectStore:
    def __init__(self, root: str | Path | None = None):
        default = os.getenv('DOCX_STUDIO_DATA_DIR', '.docxgen_data')
        self.root = Path(root or default).expanduser().resolve()
        self.artifacts = self.root / 'artifacts'
        self.artifacts.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / 'projects.sqlite3'
        self._init_db()

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.db_path, timeout=15)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys = ON')
            with conn:
                yield conn

    def _init_db(self):
        with self._connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                prompt TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                version INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS versions (
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                version INTEGER NOT NULL,
                ast_json TEXT NOT NULL,
                artifact_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, version)
            );
            ''')

    def list_projects(self) -> list[Project]:
        with self._connect() as db:
            rows = db.execute('SELECT * FROM projects ORDER BY updated_at DESC, id DESC').fetchall()
        return [Project(**dict(row)) for row in rows]

    def get_project(self, project_id: str) -> Project | None:
        with self._connect() as db:
            row = db.execute('SELECT * FROM projects WHERE id = ?', (project_id,)).fetchone()
        return Project(**dict(row)) if row else None

    def get_ast(self, project_id: str, version: int | None = None) -> DocumentAST:
        with self._connect() as db:
            if version is None:
                row = db.execute('''SELECT v.ast_json FROM versions v JOIN projects p
                    ON p.id=v.project_id AND p.version=v.version WHERE p.id=?''', (project_id,)).fetchone()
            else:
                row = db.execute('SELECT ast_json FROM versions WHERE project_id=? AND version=?',
                                 (project_id, version)).fetchone()
        if row is None:
            raise KeyError(f'Project or version not found: {project_id}')
        return DocumentAST.model_validate_json(row['ast_json'])

    def read_docx(self, project_id: str, version: int | None = None) -> bytes:
        # Resolve the filename ONLY from DB, never from user-supplied paths.
        with self._connect() as db:
            if version is None:
                row = db.execute('''SELECT v.artifact_name FROM versions v JOIN projects p
                    ON p.id=v.project_id AND p.version=v.version WHERE p.id=?''', (project_id,)).fetchone()
            else:
                row = db.execute('SELECT artifact_name FROM versions WHERE project_id=? AND version=?',
                                 (project_id, version)).fetchone()
        if row is None:
            raise KeyError(f'Project or version not found: {project_id}')
        filename = row['artifact_name']
        path = (self.artifacts / filename).resolve()
        if path.parent != self.artifacts.resolve():
            raise ValueError('Unsafe artifact path in database')
        return path.read_bytes()

    def save_new(self, *, prompt: str, provider: str, model: str, ast: DocumentAST, docx: bytes) -> Project:
        if not docx.startswith(b'PK'):
            raise ValueError('Not a DOCX/ZIP payload')
        project_id = str(uuid4())
        version = 1
        created_at = utc_now()
        artifact = f'{project_id}-v{version}.docx'
        path = self.artifacts / artifact
        tmp = self.artifacts / f'.{uuid4().hex}.tmp'
        try:
            tmp.write_bytes(docx)
            os.replace(tmp, path)
            with self._connect() as db:
                db.execute('INSERT INTO projects VALUES (?,?,?,?,?,?,?,?)',
                           (project_id, ast.metadata.title, prompt, provider, model, created_at, created_at, version))
                db.execute('INSERT INTO versions VALUES (?,?,?,?,?)',
                           (project_id, version, ast.model_dump_json(), artifact, created_at))
        except Exception:
            tmp.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            raise
        return Project(project_id, ast.metadata.title, prompt, provider, model, created_at, created_at, version)

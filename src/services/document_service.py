"""Application boundary shared by Streamlit and future CLI/API.

LLM planning is injected for offline unit tests. No API keys are stored.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from zipfile import BadZipFile, ZipFile
from docx import Document

from src.agents.planner import GROQ_MODELS, plan_document
from src.core.docx_compiler import compile_document
from src.models.ast_schema import DocumentAST
from src.storage.project_store import Project, ProjectStore

GROQ_MODEL_OPTIONS = GROQ_MODELS


@dataclass(frozen=True)
class GeneratedDocument:
    project: Project
    ast: DocumentAST
    docx: bytes


class DocumentService:
    def __init__(self, store: ProjectStore | None = None,
                 planner: Callable[..., DocumentAST] = plan_document,
                 compiler: Callable[..., Path] = compile_document):
        self.store = store if store is not None else ProjectStore()
        self.planner = planner
        self.compiler = compiler

    def generate(self, prompt: str, *, model: str = GROQ_MODEL_OPTIONS[0],
                 materials: str = '', requirements: str = '', cover: bytes | None = None,
                 body_format: tuple[str, int, float] | None = None) -> GeneratedDocument:
        prompt = prompt.strip()
        if not (10 <= len(prompt) <= 20000):
            raise ValueError('ТЗ должно содержать от 10 до 20000 символов.')
        if model not in GROQ_MODEL_OPTIONS:
            raise ValueError('Выберите модель Groq из поддерживаемого списка.')
        if requirements.strip():
            prompt += '\n\nТребования к содержанию и структуре:\n' + requirements.strip()
        if materials.strip():
            prompt += '\n\nИсходные материалы (сохрани факты и числовые значения):\n' + materials.strip()
        with tempfile.TemporaryDirectory(prefix='docxgen-') as tmp:
            output = Path(tmp) / 'document.docx'
            options = {}
            if cover is not None:
                template = Path(tmp) / 'cover.docx'
                template.write_bytes(cover)
                try:
                    Document(template)
                except Exception as exc:
                    raise ValueError('Не удалось прочитать титульник. Загрузите документ Word (.docx).') from exc
                options.update(template=template, cover=True)
            if body_format:
                options['body_format'] = body_format
            ast = self.planner(prompt, provider='groq', model=model)
            if not isinstance(ast, DocumentAST):
                ast = DocumentAST.model_validate(ast)
            self.compiler(ast, output, **options)
            data = output.read_bytes()
        self._validate_docx(data)
        project = self.store.save_new(prompt=prompt, provider='groq', model=model, ast=ast, docx=data)
        return GeneratedDocument(project=project, ast=ast, docx=data)

    @staticmethod
    def _validate_docx(data: bytes) -> None:
        import io
        try:
            with ZipFile(io.BytesIO(data)) as package:
                bad = package.testzip()
                names = set(package.namelist())
                if bad is not None or not {'[Content_Types].xml', 'word/document.xml'} <= names:
                    raise ValueError('DOCX package failed structural checks')
        except (BadZipFile, OSError) as exc:
            raise ValueError('Compiler returned an invalid DOCX') from exc

    def list_projects(self) -> list[Project]:
        return self.store.list_projects()

    def get_project(self, project_id: str) -> Project | None:
        return self.store.get_project(project_id)

    def get_document(self, project_id: str) -> GeneratedDocument:
        project = self.store.get_project(project_id)
        if project is None:
            raise KeyError('Project not found')
        return GeneratedDocument(project, self.store.get_ast(project_id), self.store.read_docx(project_id))

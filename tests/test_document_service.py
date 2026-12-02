"""Offline tests: no Groq API or Streamlit installation required."""
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from src.models.ast_schema import DocumentAST
from src.services.document_service import DocumentService, GROQ_MODEL_OPTIONS
from src.storage.project_store import ProjectStore


def example_ast():
    return DocumentAST.model_validate({
        'metadata': {'title': 'Отчёт MVP', 'enable_toc': False},
        'sections': [{'id': '1', 'title': '1. Итоги', 'level': 1,
                      'blocks': [{'type': 'paragraph', 'text': 'Проверка генерации.'}]}],
    })


def test_end_to_end_offline(tmp_path):
    requests = []
    def planner(prompt, *, provider, model):
        requests.append((prompt, provider, model))
        return example_ast()
    store = ProjectStore(tmp_path / 'storage')
    service = DocumentService(store, planner=planner)
    result = service.generate('Создай отчёт по проекту', model=GROQ_MODEL_OPTIONS[1])
    assert requests == [('Создай отчёт по проекту', 'groq', GROQ_MODEL_OPTIONS[1])]
    assert result.project.version == 1
    assert store.get_ast(result.project.id).metadata.title == 'Отчёт MVP'
    assert service.get_document(result.project.id).docx == result.docx
    assert len(service.list_projects()) == 1
    assert '[Content_Types].xml' in ZipFile(store.artifacts / f'{result.project.id}-v1.docx').namelist()
    doc = Document(store.artifacts / f'{result.project.id}-v1.docx')
    assert 'Отчёт MVP' in [p.text for p in doc.paragraphs]
    assert len(ProjectStore(tmp_path / 'storage').list_projects()) == 1


def test_invalid_request_does_not_save(tmp_path):
    service = DocumentService(ProjectStore(tmp_path / 'db'), planner=lambda *a, **k: example_ast())
    with pytest.raises(ValueError, match='20000'):
        service.generate('short')
    with pytest.raises(ValueError, match='модель'):
        service.generate('Создай технический отчёт', model='unknown')
    assert not service.list_projects()


def test_compilation_failure_does_not_leave_project(tmp_path):
    def compiler(ast, path):
        raise RuntimeError('failed')
    store = ProjectStore(tmp_path / 'db')
    service = DocumentService(store, planner=lambda *a, **k: example_ast(), compiler=compiler)
    with pytest.raises(RuntimeError, match='failed'):
        service.generate('Создай технический отчёт')
    assert store.list_projects() == []


def test_corrupt_artifact_rejected(tmp_path):
    def compiler(ast, path):
        Path(path).write_bytes(b'bad file')
    service = DocumentService(ProjectStore(tmp_path / 'db'),
                              planner=lambda *a, **k: example_ast(), compiler=compiler)
    with pytest.raises(ValueError, match='invalid DOCX'):
        service.generate('Создай технический отчёт')
    assert service.list_projects() == []


def test_missing_project(tmp_path):
    service = DocumentService(ProjectStore(tmp_path / 'db'))
    with pytest.raises(KeyError):
        service.get_document('missing')


def test_cover_materials_and_body_format(tmp_path):
    cover = Document()
    cover.add_paragraph('Титульный лист')
    cover.sections[0].footer.paragraphs[0].text = 'Кафедра'
    source = tmp_path / 'cover.docx'
    cover.save(source)

    def planner(prompt, **kwargs):
        assert '42 участника' in prompt
        assert 'Один раздел' in prompt
        return example_ast()

    service = DocumentService(ProjectStore(tmp_path / 'db'), planner=planner)
    result = service.generate('Подготовь отчёт', materials='42 участника', requirements='Один раздел',
                              cover=source.read_bytes(), body_format=('Arial', 14, 1.5))
    from io import BytesIO
    doc = Document(BytesIO(service.get_document(result.project.id).docx))
    assert doc.paragraphs[0].text == 'Титульный лист'
    assert doc.paragraphs[1]._p.xpath('./w:r/w:br[@w:type="page"]')
    assert doc.sections[0].footer.paragraphs[0].text == 'Кафедра'
    assert doc.paragraphs[-1].runs[0].font.name == 'Arial'
    assert doc.paragraphs[-1].runs[0].font.size.pt == 14
    assert doc.paragraphs[-1].paragraph_format.line_spacing == 1.5


def test_invalid_cover_rejected_before_planning(tmp_path):
    service = DocumentService(ProjectStore(tmp_path), planner=lambda *a, **kw: pytest.fail('planner called'))
    with pytest.raises(ValueError, match='титульник'):
        service.generate('Подготовь отчёт', cover=b'invalid')
    assert not service.list_projects()

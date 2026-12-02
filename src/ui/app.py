"""Local Streamlit workspace. Run with: streamlit run src/ui/app.py"""
from __future__ import annotations

import logging
from pathlib import Path
import sys

# Streamlit executes this file directly, so ensure the repository root is importable.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st
from src.services.document_service import DocumentService, GROQ_MODEL_OPTIONS

logger = logging.getLogger(__name__)

st.set_page_config(page_title='DocxGen Studio', page_icon='📄', layout='wide')


@st.cache_resource
def get_service() -> DocumentService:
    return DocumentService()


st.title('📄 DocxGen Studio')
st.caption('Локальное рабочее пространство: ТЗ → Groq → Document AST → Word')
service = get_service()

created_project = st.session_state.pop('created_project', None)
if created_project:
    st.session_state['project_id'] = created_project.id
    st.success(f'Создан проект «{created_project.title}». Документ сохранён.')

with st.sidebar:
    st.header('Мои проекты')
    st.caption('Данные сохраняются только на этом компьютере.')
    projects = service.list_projects()
    labels = {p.id: f'{p.title} · v{p.version}' for p in projects}
    choices = ['__new__'] + [p.id for p in projects]
    project_id = st.selectbox('Выберите проект', choices,
                              format_func=lambda x: '➕ Новый документ' if x == '__new__' else labels[x],
                              key='project_id')
    st.divider()
    st.caption('Задание и текстовые материалы отправляются в Groq. Титульник обрабатывается локально.')

if project_id == '__new__':
    st.subheader('Новый документ')
    with st.form('generation'):
        model = st.selectbox('Модель Groq', GROQ_MODEL_OPTIONS, index=0)
        prompt = st.text_area('Техническое задание', height=100,
                              placeholder='Например: Подготовь аналитический отчёт для руководства...')
        cover = st.file_uploader('Готовый титульный лист Word', type=['docx'],
                                 help='Все страницы файла войдут в начало документа. Заполните титульник до загрузки.')
        materials = st.text_area('Исходные материалы', height=180)
        requirements = st.text_area('Требования к содержанию и структуре', height=80)
        format_body = st.checkbox('Задать оформление абзацев основного текста')
        with st.expander('Параметры основного текста'):
            font = st.selectbox('Шрифт', ['Times New Roman', 'Arial', 'Calibri'])
            size = st.number_input('Размер, пт', 8, 24, 14)
            spacing = st.selectbox('Межстрочный интервал', [1.0, 1.15, 1.5, 2.0], index=2)
        submitted = st.form_submit_button('Сгенерировать DOCX', type='primary')
    if submitted:
        try:
            with st.spinner('Генерация AST и сборка DOCX...'):
                result = service.generate(prompt, model=model, materials=materials, requirements=requirements,
                                          cover=cover.getvalue() if cover is not None else None,
                                          body_format=(font, size, spacing) if format_body else None)
        except ValueError as exc:
            st.error(f'Не удалось создать документ: {exc}')
        except Exception:
            logger.exception('Document generation failed')
            st.error('Не удалось создать документ. Подробности в журнале Streamlit.')
        else:
            st.session_state['created_project'] = result.project
            st.rerun()

if project_id != '__new__':
    try:
        result = service.get_document(project_id)
    except (KeyError, OSError, ValueError) as exc:
        st.error(f'Не удалось открыть проект: {exc}')
    else:
        st.subheader(result.project.title)
        st.caption(f'Модель: {result.project.model} · Версия: {result.project.version} · Создан: {result.project.created_at}')
        left, right = st.columns([1, 1])
        with left:
            st.markdown('#### Исходное ТЗ')
            st.write(result.project.prompt)
            st.markdown('#### Структура документа')
            for section in result.ast.sections:
                st.write(f'{"　" * (section.level - 1)}• {section.title} ({len(section.blocks)} блоков)')
        with right:
            st.markdown('#### Документ')
            st.info('DOCX готов. Полноценный постраничный предпросмотр будет добавлен на следующем этапе.')
            st.download_button('⬇️ Скачать DOCX', data=result.docx,
                               file_name=f'docxgen-{result.project.id[:8]}.docx',
                               mime='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                               type='primary')
            with st.expander('Посмотреть Document AST (JSON)'):
                st.json(result.ast.model_dump(mode='json'))

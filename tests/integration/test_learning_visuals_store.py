"""Candidate diagrams, blackboard beats, optimistic edits and tenant boundaries."""

from dataclasses import replace

import pytest
from test_group_store import OWNER
from test_group_store import group_db as group_db
from test_learning_exam_store import ME, NOW, THEM, uid
from test_learning_exam_store import exam_db as exam_db

from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_content import PostgresContentStore
from mantle.substrate.learning_content_protocol import Book, Chapter, Section
from mantle.substrate.learning_protocol import LearningConflict, LearningNotFound, Space
from mantle.substrate.learning_visuals import PostgresVisualStore
from mantle.substrate.learning_visuals_fakes import InMemoryVisualStore
from mantle.substrate.learning_visuals_protocol import Lesson, Visual, VisualStore

SPACE, SECTION = uid(610), uid(613)


@pytest.fixture
async def postgres_visuals(exam_db: Database) -> PostgresVisualStore:
    db = exam_db
    await PostgresLearningStore(db).save_space(ME, Space(SPACE, "Study", "interview"), NOW)
    content = PostgresContentStore(db)
    book = await content.save_book(ME, Book(uid(611), SPACE, "Book"), NOW)
    chapter = await content.save_chapter(ME, Chapter(uid(612), book.id, 0, "Chapter"), NOW)
    await content.save_section(ME, Section(SECTION, chapter.id, 0, "Section"), NOW)
    return PostgresVisualStore(db)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def visuals(request: pytest.FixtureRequest) -> VisualStore:
    if request.param == "postgres":
        return request.getfixturevalue("postgres_visuals")
    return InMemoryVisualStore({(OWNER, SPACE)}, {(OWNER, SECTION)})


async def test_approval_and_section_isolation(visuals: VisualStore) -> None:
    v = Visual(uid(614), SPACE, "flow1", "Training", "flow", {"steps": [1]}, {"why": "order"})
    draft = await visuals.save_visual(ME, v, NOW)
    assert await visuals.visuals(ME, SPACE, status="approved") == []
    assert await visuals.get_visual(ME, v.id) == draft
    with pytest.raises(LearningConflict):
        await visuals.save_visual(ME, replace(v, id=uid(615)), NOW)
    final = await visuals.save_visual(ME, replace(draft, status="approved"), NOW, expected=1)
    assert final.version == 2
    assert await visuals.visuals(ME, status="approved") == [final]
    with pytest.raises(LearningConflict):
        await visuals.save_visual(ME, v, NOW, expected=1)
    lesson = Lesson(uid(616), SECTION, "Demo", ({"say": "first"},))
    saved = await visuals.save_lesson(ME, lesson, NOW)
    updated = await visuals.save_lesson(
        ME, replace(saved, beats=({"say": "next"},)), NOW, expected=1
    )
    assert updated.version == 2 and await visuals.lessons(ME, SECTION) == [updated]
    with pytest.raises(LearningConflict):
        await visuals.save_lesson(ME, lesson, NOW, expected=1)
    assert await visuals.visuals(THEM, SPACE) == []
    with pytest.raises(LearningNotFound):
        await visuals.get_visual(THEM, v.id)
    with pytest.raises(LearningNotFound):
        await visuals.save_visual(THEM, v, NOW)
    with pytest.raises(LearningNotFound):
        await visuals.lessons(THEM, SECTION)
    with pytest.raises(LearningNotFound):
        await visuals.save_lesson(THEM, lesson, NOW)
    with pytest.raises(LearningNotFound):
        await visuals.delete_lesson(THEM, lesson.id)
    assert await visuals.lessons(ME, SECTION) == [updated]
    await visuals.delete_lesson(ME, lesson.id)
    assert await visuals.lessons(ME, SECTION) == []
    with pytest.raises(LearningNotFound):
        await visuals.delete_lesson(ME, lesson.id)

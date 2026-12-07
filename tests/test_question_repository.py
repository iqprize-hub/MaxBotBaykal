import pytest

from db import Database
from db.models import UserQuestion
from dto import AnswerResult, QuestionCreateDTO
from repositories import QuestionRepository


async def _ask(
    repository: QuestionRepository,
    title: str,
) -> int:
    return await repository.create(
        QuestionCreateDTO(
            user_id=100,
            title=title,
            text="Текст вопроса",
        )
    )


@pytest.mark.asyncio
async def test_create_and_get_question(db: Database) -> None:
    repository = QuestionRepository(db.session_factory)

    question_id = await repository.create(
        QuestionCreateDTO(
            user_id=100,
            title="Вопрос о гранте",
            text="Как подать заявку?",
            phone="+79999999999",
            email="user@example.com",
        )
    )

    question = await repository.get_question(question_id)

    assert question is not None
    assert question.id == question_id
    assert question.user_id == 100
    assert question.title == "Вопрос о гранте"
    assert question.text == "Как подать заявку?"
    assert question.phone == "+79999999999"
    assert question.email == "user@example.com"
    assert not question.answered
    assert question.answer_text is None
    assert question.answered_at is None


@pytest.mark.asyncio
async def test_unanswered_pagination(db: Database) -> None:
    repository = QuestionRepository(db.session_factory)

    first_id = await _ask(repository, "Первый вопрос")
    second_id = await _ask(repository, "Второй вопрос")
    third_id = await _ask(repository, "Третий вопрос")

    first_page, total = await repository.get_unanswered(limit=2, offset=0)

    assert total == 3
    assert [question.id for question in first_page] == [first_id, second_id]

    second_page, total = await repository.get_unanswered(limit=2, offset=2)

    assert total == 3
    assert [question.id for question in second_page] == [third_id]


@pytest.mark.asyncio
async def test_answer_question_only_once(db: Database) -> None:
    repository = QuestionRepository(db.session_factory)
    question_id = await _ask(repository, "Вопрос")

    result = await repository.answer(
        question_id,
        "Первый ответ",
        admin_id=777,
    )

    assert result == AnswerResult.OK

    question = await repository.get_question(question_id)

    assert question is not None
    assert question.answered
    assert question.answer_text == "Первый ответ"
    assert question.answered_at is not None

    async with db.session_factory() as session:
        stored_question = await session.get(UserQuestion, question_id)

        assert stored_question is not None
        assert stored_question.answered_by == 777

    repeated_result = await repository.answer(
        question_id,
        "Попытка перезаписать ответ",
        admin_id=888,
    )

    assert repeated_result == AnswerResult.ALREADY_ANSWERED

    question = await repository.get_question(question_id)
    assert question is not None
    assert question.answer_text == "Первый ответ"

    unanswered, total = await repository.get_unanswered(limit=10, offset=0)

    assert unanswered == []
    assert total == 0


@pytest.mark.asyncio
async def test_answer_missing_question(db: Database) -> None:
    repository = QuestionRepository(db.session_factory)

    result = await repository.answer(
        999,
        "Ответ",
        admin_id=777,
    )

    assert result == AnswerResult.NOT_FOUND
    assert await repository.get_question(999) is None

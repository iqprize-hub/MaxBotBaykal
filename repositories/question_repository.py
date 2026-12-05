from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import UserQuestion
from dto import AnswerResult, QuestionCreateDTO, QuestionDTO


class QuestionRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create(self, data: QuestionCreateDTO) -> int:
        async with self._session_factory() as session:
            question = UserQuestion(
                user_id=data.user_id,
                topic=data.title,
                text=data.text,
                phone=data.phone,
                email=data.email,
            )
            session.add(question)
            await session.flush()

            question_id = question.question_id
            await session.commit()
            return question_id

    async def get_question(self, question_id: int) -> QuestionDTO | None:
        async with self._session_factory() as session:
            question = await session.get(UserQuestion, question_id)

            if question is None:
                return None

            return self._to_dto(question)

    async def get_unanswered(
        self,
        limit: int,
        offset: int,
    ) -> tuple[list[QuestionDTO], int]:
        async with self._session_factory() as session:
            condition = UserQuestion.is_answered.is_(False)

            total = await session.scalar(
                select(func.count(UserQuestion.question_id)).where(condition)
            )

            result = await session.execute(
                select(UserQuestion)
                .where(condition)
                .order_by(
                    UserQuestion.created_at,
                    UserQuestion.question_id,
                )
                .limit(limit)
                .offset(offset)
            )

            items = [self._to_dto(question) for question in result.scalars().all()]
            return items, int(total or 0)

    async def answer(
        self,
        question_id: int,
        text: str,
        admin_id: int,
    ) -> AnswerResult:
        async with self._session_factory() as session:
            statement = (
                update(UserQuestion)
                .where(
                    UserQuestion.question_id == question_id,
                    UserQuestion.is_answered.is_(False),
                )
                .values(
                    is_answered=True,
                    answer=text,
                    answered_by=admin_id,
                    answered_at=func.now(),
                )
                .returning(UserQuestion.question_id)
            )

            updated_id = await session.scalar(statement)

            if updated_id is not None:
                await session.commit()
                return AnswerResult.OK

            answered = await session.scalar(
                select(UserQuestion.is_answered).where(UserQuestion.question_id == question_id)
            )
            await session.rollback()

            if answered is None:
                return AnswerResult.NOT_FOUND

            return AnswerResult.ALREADY_ANSWERED

    @staticmethod
    def _to_dto(question: UserQuestion) -> QuestionDTO:
        return QuestionDTO(
            id=question.question_id,
            user_id=question.user_id,
            title=question.topic,
            text=question.text,
            phone=question.phone,
            email=question.email,
            answered=question.is_answered,
            answer_text=question.answer,
            created_at=question.created_at,
            answered_at=question.answered_at,
        )

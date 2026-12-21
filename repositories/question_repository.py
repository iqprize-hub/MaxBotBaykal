from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import UserQuestion
from dto import AnswerResult, QuestionCreateDTO, QuestionDTO


class QuestionRepository:
    """Репозиторий для работы с вопросами пользователей.

    Инкапсулирует доступ к таблице ``user_questions``. Наружу отдаёт DTO,
    а не ORM-модели. Для каждой операции открывается отдельная короткая
    сессия.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Создать репозиторий.

        Args:
            session_factory: Фабрика асинхронных сессий SQLAlchemy.
        """
        self._session_factory = session_factory

    async def create(self, data: QuestionCreateDTO) -> int:
        """Создать новый вопрос пользователя.

        Новый вопрос сохраняется как неотвеченный.

        Args:
            data: Данные вопроса: автор, тема, текст и необязательные
                контакты (телефон, email).

        Returns:
            Идентификатор созданного вопроса.
        """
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
        """Получить вопрос по идентификатору.

        Args:
            question_id: Идентификатор вопроса.

        Returns:
            DTO вопроса либо ``None``, если вопрос не найден.
        """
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
        """Получить страницу неотвеченных вопросов.

        Вопросы отсортированы от старых к новым, чтобы самые давние
        обрабатывались первыми.

        Args:
            limit: Максимальное число вопросов на странице.
            offset: Сколько вопросов пропустить от начала выборки.

        Returns:
            Кортеж из двух элементов: список DTO вопросов текущей
            страницы и общее число неотвеченных вопросов (без учёта
            ``limit`` и ``offset``, удобно для постраничной навигации).
        """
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
        """Сохранить ответ на вопрос.

        Ответ записывается только если вопрос ещё не был отвечен.

        Args:
            question_id: Идентификатор вопроса.
            text: Текст ответа.
            admin_id: Идентификатор администратора, давшего ответ.

        Returns:
            ``AnswerResult.OK``, если ответ сохранён;
            ``AnswerResult.ALREADY_ANSWERED``, если на вопрос уже
            ответили; ``AnswerResult.NOT_FOUND``, если вопроса с таким
            идентификатором нет.
        """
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
        """Преобразовать ORM-модель вопроса в DTO.

        Args:
            question: ORM-модель вопроса.

        Returns:
            DTO вопроса.
        """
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

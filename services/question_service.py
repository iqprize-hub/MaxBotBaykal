from dto import TEXT_MAX, AnswerResult, Page, QuestionCreateDTO, QuestionDTO
from exceptions import (
    AdminAuthorizationFailedError,
    InvalidArgumentError,
    InvalidBlockError,
    QuestionNotFoundError,
    QuestionOperationError,
)
from repositories.question_repository import QuestionRepository
from services import AdminService


class QuestionService:
    def __init__(self, admin_service: AdminService, repository: QuestionRepository, page_size: int):
        if page_size <= 0:
            raise InvalidArgumentError("Некорректный размер страницы")
        self._admin_service = admin_service
        self._repository = repository
        self._page_size = page_size

    async def ask(self, data: QuestionCreateDTO) -> int:
        return await self._repository.create(data)

    async def get_question(self, question_id: int) -> QuestionDTO:
        question = await self._repository.get_question(question_id)
        if question is None:
            raise QuestionNotFoundError("Вопрос не найден")
        return question

    # Методы администратора
    async def unanswered_questions(self, admin_id: int, page: int = 0) -> Page[QuestionDTO]:
        await self._ensure_admin(admin_id)
        QuestionService._validate_page(page)
        items, total = await self._repository.get_unanswered(self._page_size,
                                                            page * self._page_size)
        QuestionService._validate_page_items(items, total, page)
        return Page(items=items, total=total, page=page, page_size=self._page_size)

    async def answer(self, admin_id: int, question_id: int, text: str) -> None:
        await self._ensure_admin(admin_id)

        text = text.strip()
        if not text:
            raise InvalidArgumentError("Ответ не может быть пустым")
        if len(text) > TEXT_MAX:
            raise InvalidArgumentError(f"Ответ не может превышать {TEXT_MAX} символов")

        result = await self._repository.answer(question_id, text, admin_id)

        if result == AnswerResult.OK:
            return
        if result == AnswerResult.NOT_FOUND:
            raise QuestionNotFoundError("Вопрос не найден")
        if result == AnswerResult.ALREADY_ANSWERED:
            raise QuestionOperationError("На вопрос уже есть ответ")
        raise QuestionOperationError(f"Не удалось сохранить ответ: {result}")

    # Вспомогательные методы
    @staticmethod
    def _validate_page(page: int) -> None:
        if page < 0:
            raise InvalidArgumentError("Некорректный номер страницы")

    @staticmethod
    def _validate_page_items(items: list[QuestionDTO], total: int, page: int) -> None:
        if total > 0 and not items:
            if page == 0:
                raise InvalidBlockError("Страница пустая")
            raise InvalidArgumentError("Некорректный номер страницы")

    async def _ensure_admin(self, admin_id: int) -> None:
        if not self._admin_service.is_admin(admin_id):#здесь убрал
            raise AdminAuthorizationFailedError("Пользователь - не админ")

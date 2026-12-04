from dto import AnswerResult, QuestionCreateDTO, QuestionDTO


class QuestionRepository:
    async def create(self, data: QuestionCreateDTO) -> int:
        pass

    async def get_question(self, question_id: int) -> QuestionDTO | None:
        pass

    async def get_unanswered(self, limit: int, offset: int) -> tuple[list[QuestionDTO], int]:
        pass

    async def answer(self, question_id: int, text: str, admin_id: int) -> AnswerResult:
        pass

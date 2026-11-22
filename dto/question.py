from enum import StrEnum
from datetime import datetime
from pydantic import BaseModel, Field
from dto.common import (
    ReadDTO, TEXT_MAX, TITLE_MAX, URL_MAX, ModerationStatus
)


class QuestionCreateDTO(BaseModel):
    user_id: int
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    text: str = Field(min_length=1, max_length=TEXT_MAX)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=254)

class QuestionDTO(ReadDTO):
    id: int
    user_id: int
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    text: str = Field(min_length=1, max_length=TEXT_MAX)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=254)
    answered: bool
    answer_text: str | None
    created_at: datetime
    answered_at: datetime | None
    

class AnswerResult(StrEnum):
    OK = 'ok'
    NOT_FOUND = 'not_found'
    ALREADY_ANSWERED = 'already_answered'
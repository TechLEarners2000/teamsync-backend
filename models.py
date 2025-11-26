from typing import Optional
from pydantic import BaseModel


class User(BaseModel):
    userId: str
    name: Optional[str]
    email: Optional[str]
    joined_at: str
    room: Optional[str]
    status: str


class Task(BaseModel):
    userId: str
    task: str
    started_at: str
    ended_at: Optional[str]
    progress: int


class ActivityEvent(BaseModel):
    time: str
    event_type: str
    user_id: str
    details: dict

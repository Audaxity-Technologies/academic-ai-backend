from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.user import User


class UserRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(self, user: User) -> User:
        self.db.add(user)
        self.db.flush()
        self.db.refresh(user)
        return user

    def get_by_id(self, user_id: UUID) -> User | None:
        stmt = select(User).where(User.id == user_id)
        return self.db.scalar(stmt)

    def get_by_email(self, email: str) -> User | None:
        """Case-insensitive, as email addresses are in practice.

        An exact match let PROF@uni.edu register beside prof@uni.edu and then
        claim invitations, which are matched in lower case. New addresses are
        stored lowered (AuthService.register); this also finds older accounts
        saved with capitals.
        """
        return self.db.scalar(select(User).where(
            func.lower(User.email) == email.strip().lower()))

    def update(self, user: User) -> User:
        self.db.flush()
        self.db.refresh(user)
        return user
"""Repository for institutions, settings, and memberships."""
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.institution import Institution, InstitutionMembership, InstitutionSettings


class InstitutionRepository:
    def __init__(self, db: Session):
        self.db = db

    def create_institution(self, institution: Institution) -> Institution:
        self.db.add(institution)
        self.db.flush()
        return institution

    def get_by_id(self, institution_id: UUID, load_settings: bool = False) -> Institution | None:
        stmt = select(Institution).where(Institution.id == institution_id)
        if load_settings:
            stmt = stmt.options(selectinload(Institution.settings))
        return self.db.scalar(stmt)

    def get_by_slug(self, slug: str, load_settings: bool = False) -> Institution | None:
        stmt = select(Institution).where(Institution.slug == slug)
        if load_settings:
            stmt = stmt.options(selectinload(Institution.settings))
        return self.db.scalar(stmt)

    def update_institution(self, institution: Institution) -> Institution:
        self.db.flush()
        self.db.refresh(institution)
        return institution

    def create_settings(self, settings: InstitutionSettings) -> InstitutionSettings:
        self.db.add(settings)
        self.db.flush()
        return settings

    def get_settings(self, institution_id: UUID) -> InstitutionSettings | None:
        stmt = select(InstitutionSettings).where(
            InstitutionSettings.institution_id == institution_id
        )
        return self.db.scalar(stmt)

    def update_settings(self, settings: InstitutionSettings) -> InstitutionSettings:
        self.db.flush()
        self.db.refresh(settings)
        return settings

    def create_membership(self, membership: InstitutionMembership) -> InstitutionMembership:
        self.db.add(membership)
        self.db.flush()
        return membership

    def get_membership(self, institution_id: UUID, user_id: UUID) -> InstitutionMembership | None:
        stmt = select(InstitutionMembership).where(
            InstitutionMembership.institution_id == institution_id,
            InstitutionMembership.user_id == user_id,
        )
        return self.db.scalar(stmt)

    def list_user_memberships(
        self,
        user_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> list[InstitutionMembership]:
        stmt = (
            select(InstitutionMembership)
            .options(selectinload(InstitutionMembership.institution))
            .where(InstitutionMembership.user_id == user_id)
            .order_by(InstitutionMembership.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all())

    def count_user_memberships(self, user_id: UUID) -> int:
        stmt = (
            select(func.count(InstitutionMembership.id))
            .where(InstitutionMembership.user_id == user_id)
        )
        return self.db.scalar(stmt) or 0

    def list_institution_members(
        self,
        institution_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> list[InstitutionMembership]:
        stmt = (
            select(InstitutionMembership)
            .where(InstitutionMembership.institution_id == institution_id)
            .order_by(InstitutionMembership.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(self.db.scalars(stmt).all())

    def count_institution_members(self, institution_id: UUID) -> int:
        stmt = (
            select(func.count(InstitutionMembership.id))
            .where(InstitutionMembership.institution_id == institution_id)
        )
        return self.db.scalar(stmt) or 0

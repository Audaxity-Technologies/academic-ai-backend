"""Service layer for institution lifecycle, settings, and memberships."""
import re
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import features
from app.models.institution import (
    COACHING,
    COLLEGE,
    INSTITUTION_TYPES,
    MEMBERSHIP_ACTIVE,
    ROLE_ADMINISTRATOR,
    ROLE_OWNER,
    SCHOOL,
    STATUS_ACTIVE,
    Institution,
    InstitutionMembership,
    InstitutionSettings,
)
from app.models.user import User
from app.repositories.institution_repository import InstitutionRepository
from app.schemas.institution import (
    InstitutionCreate,
    InstitutionSettingsCreate,
    InstitutionSettingsUpdate,
    InstitutionUpdate,
)
from app.services.institution_scope import active_assignments

DEFAULT_HIERARCHIES = {
    SCHOOL: {
        "level_name": "Grade",
        "group_name": "Section",
        "period_name": "Term",
        "curriculum_name": "Board",
    },
    COACHING: {
        "level_name": "Programme",
        "group_name": "Batch",
        "period_name": "Cycle",
        "curriculum_name": "Target Exam",
    },
    COLLEGE: {
        "level_name": "Year",
        "group_name": "Section",
        "period_name": "Semester",
        "curriculum_name": "Department",
    },
}


def slugify(text: str) -> str:
    """Generate a clean URL-friendly slug from arbitrary text."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_-]+", "-", text)
    text = re.sub(r"^-+|-+$", "", text)
    return text or "institution"


class InstitutionService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = InstitutionRepository(db)

    def create_institution(
        self,
        data: InstitutionCreate,
        creator: User,
    ) -> tuple[Institution, InstitutionMembership]:
        """Atomically create an institution, its default settings, and the owner membership."""
        name = data.name.strip()
        if not name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Institution name cannot be blank",
            )

        if data.institution_type not in INSTITUTION_TYPES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid institution type. Supported types: {', '.join(INSTITUTION_TYPES)}",
            )

        slug = (data.slug or slugify(name)).lower().strip()
        if not re.match(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", slug):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Slug must contain only lowercase alphanumeric characters and hyphens",
            )

        existing_slug = self.repo.get_by_slug(slug)
        if existing_slug:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Institution slug '{slug}' is already taken",
            )

        try:
            # 1. Institution Entity
            institution = Institution(
                name=name,
                slug=slug,
                institution_type=data.institution_type,
                description=data.description,
                status=STATUS_ACTIVE,
            )
            self.repo.create_institution(institution)

            # 2. Institution Settings
            settings_in = data.settings or InstitutionSettingsCreate()
            default_hierarchy = DEFAULT_HIERARCHIES.get(data.institution_type, {})
            hierarchy_config = settings_in.hierarchy_config or default_hierarchy

            settings = InstitutionSettings(
                institution_id=institution.id,
                hierarchy_config=hierarchy_config,
                timezone=settings_in.timezone or "UTC",
                language=settings_in.language or "en",
                branding=settings_in.branding or {},
                features=self._initial_features(settings_in.features),
                min_aggregation_size=settings_in.min_aggregation_size or 5,
            )
            self.repo.create_settings(settings)

            # 3. Owner Membership
            membership = InstitutionMembership(
                institution_id=institution.id,
                user_id=creator.id,
                role=ROLE_OWNER,
                status=MEMBERSHIP_ACTIVE,
            )
            self.repo.create_membership(membership)

            # Atomic commit
            self.db.commit()
            self.db.refresh(institution)
            self.db.refresh(settings)
            self.db.refresh(membership)

            return institution, membership

        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Institution or membership conflict occurred during creation",
            ) from exc
        except Exception:
            self.db.rollback()
            raise

    def get_institution(self, institution_id: UUID) -> Institution:
        institution = self.repo.get_by_id(institution_id, load_settings=True)
        if not institution:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Institution not found",
            )
        return institution

    def update_institution(
        self,
        institution_id: UUID,
        data: InstitutionUpdate,
    ) -> Institution:
        institution = self.get_institution(institution_id)
        if data.name is not None:
            name = data.name.strip()
            if not name:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Institution name cannot be empty",
                )
            institution.name = name

        if data.description is not None:
            institution.description = data.description

        self.repo.update_institution(institution)
        self.db.commit()
        self.db.refresh(institution)
        return institution

    def get_settings(self, institution_id: UUID) -> InstitutionSettings:
        settings = self.repo.get_settings(institution_id)
        if not settings:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Institution settings not found",
            )
        return settings

    @staticmethod
    def _initial_features(requested: dict | None) -> dict[str, bool]:
        """Every switch stored explicitly for a new institution, on unless asked."""
        try:
            return {**features.normalise(None), **features.validated(requested or {})}
        except features.UnknownFeature as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown feature: {exc}",
            ) from exc

    def update_settings(
        self,
        institution_id: UUID,
        data: InstitutionSettingsUpdate,
    ) -> InstitutionSettings:
        settings = self.get_settings(institution_id)

        if data.hierarchy_config is not None:
            settings.hierarchy_config = data.hierarchy_config

        if data.timezone is not None:
            settings.timezone = data.timezone.strip()

        if data.language is not None:
            settings.language = data.language.strip()

        if data.branding is not None:
            settings.branding = data.branding

        if data.features is not None:
            # Merged into what is stored, not swapped for it: a page that sends
            # only the switch it changed must not reset the others. Stored in full
            # and under current names, so what the database says is what applies.
            try:
                changes = features.validated(data.features)
            except features.UnknownFeature as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Unknown feature: {exc}",
                ) from exc
            settings.features = {**features.normalise(settings.features), **changes}

        if data.min_aggregation_size is not None:
            if data.min_aggregation_size < 1:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="min_aggregation_size must be at least 1",
                )
            settings.min_aggregation_size = data.min_aggregation_size

        self.repo.update_settings(settings)
        self.db.commit()
        self.db.refresh(settings)
        return settings

    def list_user_institutions(
        self,
        user_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        """List all institutions where the given user holds an active membership."""
        memberships = self.repo.list_user_memberships(user_id, limit=limit, offset=offset)
        total = self.repo.count_user_memberships(user_id)

        items = []
        for m in memberships:
            inst = m.institution
            runs_it = m.role in (ROLE_OWNER, ROLE_ADMINISTRATOR)
            scoped = ([] if runs_it
                      else active_assignments(self.db, inst.id, user_id))
            items.append({
                "id": inst.id,
                "name": inst.name,
                "slug": inst.slug,
                "institution_type": inst.institution_type,
                "description": inst.description,
                "status": inst.status,
                "my_role": m.role,
                "my_membership_status": m.status,
                # A head of department is a plain member holding a scoped role, so
                # the membership role alone cannot say who the oversight pages are for.
                "has_oversight": runs_it or bool(scoped),
                "oversight_role": scoped[0].role if scoped else None,
                "created_at": inst.created_at,
            })

        return items, total

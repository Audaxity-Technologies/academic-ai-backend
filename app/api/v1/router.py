from fastapi import APIRouter, Depends

from app.core.features import require_feature

from app.api.v1.health.router import router as health_router
from app.api.v1.features import router as features_router
from app.api.v1.users.router import router as users_router
from app.api.v1.courses.router import router as courses_router
from app.api.v1.lectures.router import router as lectures_router
from app.api.v1.notes.router import router as notes_router
from app.api.v1.auth.router import router as auth_router
from app.api.v1.search.router import router as search_router
from app.api.v1.analytics.router import router as analytics_router
from app.api.v1.product_analytics import router as product_analytics_router
from app.api.v1.notifications.router import router as notifications_router
from app.api.v1.syllabus.router import router as syllabus_router
from app.api.v1.conversations.router import router as conversations_router

from app.api.v1.syllabus.router import course_router as syllabus_course_router
from app.api.v1.syllabus.coverage import router as syllabus_coverage_router

from app.api.v1.practice_exams import router as practice_exams_router

from app.api.v1.question_papers import router as question_papers_router

from app.api.v1.flashcards import router as flashcards_router

from app.api.v1.study_planner import router as study_planner_router

from app.api.v1.note_pictures import router as note_pictures_router

from app.api.v1.student_progress import router as student_progress_router

from app.api.v1.mastery import router as mastery_router

from app.api.v1.lecture_scripts import router as lecture_scripts_router
from app.api.v1.note_highlights import router as note_highlights_router
from app.api.v1.module_export import router as module_export_router
from app.api.v1.lecture_voice import router as lecture_voice_router
from app.api.v1.catchup import router as catchup_router
from app.api.v1.revision import router as revision_router

from app.api.v1.student_home import router as student_home_router
from app.api.v1.announcements import router as announcements_router
from app.api.v1.institution_invitations import router as institution_invitations_router
from app.api.v1.tutor_live import router as tutor_live_router
from app.api.v1.institutions.router import router as institutions_router
from app.api.v1.teaching import router as teaching_router
from app.api.v1.tutor import router as tutor_router

def gated(feature: str) -> dict:
    """Mount a router behind an institution feature switch (app/core/features.py).

    At the mount point rather than on each endpoint, so an endpoint added to one of
    these routers later is covered without anyone remembering to.
    """
    return {"dependencies": [Depends(require_feature(feature))]}


api_router = APIRouter(
    prefix="/api/v1",
)


api_router.include_router(health_router)
api_router.include_router(features_router)
api_router.include_router(users_router)
api_router.include_router(institutions_router)
api_router.include_router(courses_router)
api_router.include_router(lectures_router)
# Before notes_router, and it has to stay there. Routes are matched in the order they
# are registered, and notes_router owns `/notes/{note_id}`, which would otherwise
# swallow the literal `/notes/lecture-voices` and reject it as a malformed UUID. A
# two-segment path would not help: `/notes/lecture/{lecture_id}` already exists.
# tests/test_lecture_voice.py asserts the route still resolves, so a future reorder
# fails a test instead of silently removing the server voice.
api_router.include_router(lecture_voice_router, **gated("lecture_voice"))
api_router.include_router(notes_router)
api_router.include_router(search_router)
api_router.include_router(analytics_router)
api_router.include_router(product_analytics_router)
api_router.include_router(notifications_router)
api_router.include_router(auth_router)
api_router.include_router(tutor_live_router)
api_router.include_router(announcements_router, **gated("announcements"))
api_router.include_router(institution_invitations_router)
api_router.include_router(syllabus_router)
api_router.include_router(conversations_router, **gated("ai_tutor"))

api_router.include_router(syllabus_course_router)
api_router.include_router(syllabus_coverage_router)
api_router.include_router(practice_exams_router, **gated("practice_exams"))

api_router.include_router(question_papers_router, **gated("previous_papers"))

api_router.include_router(flashcards_router, **gated("flashcards"))

api_router.include_router(study_planner_router, **gated("study_planner"))

api_router.include_router(note_pictures_router)

api_router.include_router(student_progress_router)

api_router.include_router(mastery_router, **gated("mastery"))

api_router.include_router(revision_router)
api_router.include_router(catchup_router, **gated("catch_up"))
# /notes/highlights/{id} and /notes/{note_id}/highlights do not collide: the
# second needs the literal "highlights" in its last segment, which a highlight id
# never is. Order is therefore not load-bearing here, unlike lecture_voice above.
api_router.include_router(note_highlights_router)
api_router.include_router(module_export_router)
api_router.include_router(lecture_scripts_router, **gated("lecture_voice"))
# lecture_voice_router is registered above, ahead of notes_router, for the reason
# given there.

api_router.include_router(student_home_router)

# The teacher-facing planner: dashboard, teaching plan, class workspace, material.
api_router.include_router(teaching_router)
api_router.include_router(tutor_router, **gated("ai_tutor"))

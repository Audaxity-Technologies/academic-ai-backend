
from app.models.user import User
from app.models.course import Course
from app.models.syllabus import SyllabusTopic
from app.models.lecture import Lecture
from app.models.transcript import Transcript
from app.models.note import Note
from app.models.syllabus_mapping import SyllabusMapping
from app.models.rag_chunk import RAGChunk

from app.models.syllabus_document import SyllabusDocument
from app.models.syllabus_unit import SyllabusUnit
from app.models.syllabus_subtopic import SyllabusSubtopic
from app.models.syllabus_topic_link import SyllabusTopicLink
from app.models.conversation import ConversationThread, ConversationMessage
from app.models.announcement import Announcement
from app.models.institution_invitation import InstitutionInvitation
from app.models.course_invitation import CourseInvitation
from app.models.recording_consent import (
    CourseRecordingNotice,
    RecordingConsent,
)

from app.models.practice_exam import PracticeExam
from app.models.question_paper import QuestionPaper
from app.models.flashcard import Flashcard, FlashcardReview
from app.models.flashcard_deck import FlashcardDeck
from app.models.study_plan import StudyGoal, StudySession
from app.models.question_topic_mapping import QuestionTopicMapping
from app.models.topic_mastery import TopicMastery
from app.models.course_lecture_script import CourseLectureScript
from app.models.note_highlight import NoteHighlight
from app.models.lecture_script import NoteLectureScript
from app.models.academic_context import AcademicContext
from app.models.student_profile import StudentProfile
from app.models.student_bookmark import StudentBookmark
from app.models.student_notification import StudentNotification
from app.models.institution import Institution, InstitutionSettings, InstitutionMembership
from app.models.academic_structure import (
    Campus,
    Department,
    AcademicYear,
    AcademicTerm,
    AcademicGroup,
    InstitutionRoleAssignment,
)
from app.models.delivery_nudge import DeliveryNudge
from app.models.teaching_plan import (
    ClassMaterial,
    PlannedClass,
    PlannedClassTopic,
    TeachingPlan,
)

__all__ = [
    "DeliveryNudge",
    "TeachingPlan",
    "PlannedClass",
    "PlannedClassTopic",
    "ClassMaterial",
    "User",
    "Course",
    "SyllabusTopic",
    "PracticeExam",
    "QuestionPaper",
    "Flashcard",
    "FlashcardReview",
    "FlashcardDeck",
    "StudyGoal",
    "StudySession",
    "SyllabusDocument",
    "SyllabusUnit",
    "SyllabusSubtopic",
    "SyllabusTopicLink",
    "QuestionTopicMapping",
    "TopicMastery",
    "CourseLectureScript",
    "NoteHighlight",
    "NoteLectureScript",
    "AcademicContext",
    "StudentProfile",
    "StudentBookmark",
    "StudentNotification",
    "Lecture",
    "Transcript",
    "Note",
    "SyllabusMapping",
    "RAGChunk",
    "Announcement",
    "InstitutionInvitation",
    "CourseInvitation",
    "CourseRecordingNotice",
    "RecordingConsent",
    "ConversationThread",
    "ConversationMessage",
    "Institution",
    "InstitutionSettings",
    "InstitutionMembership",
    "Campus",
    "Department",
    "AcademicYear",
    "AcademicTerm",
    "AcademicGroup",
    "InstitutionRoleAssignment",
]
from app.models.product_event import ProductEvent

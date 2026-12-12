from enum import Enum


class UserRole(str, Enum):
    STUDENT = "student"
    TEACHER = "teacher"
    ADMIN = "admin"

from enum import Enum


class LectureSourceType(str, Enum):
    AUDIO = "audio"
    TRANSCRIPT = "transcript"

class LectureStatus(str, Enum):
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

class NoteStatus(str, Enum):
    DRAFT = "draft"
    APPROVED = "approved"
    REJECTED = "rejected"


# What a lecture is called before its notes exist, when the teacher gave no title.
#
# The alternative was the uploaded file's own name, and for a lecture recorded in
# the browser that name is a hash: four lectures in this database are called
# `8b162721e0e7442a81817a82d30bbd24_lecture`, and that is what the teacher's
# dashboard shows them. A hash is not a name. This placeholder is honest until the
# notes can supply a real one, and `lecture_processing` replaces exactly this
# string, so a title the teacher typed is never overwritten.
UNTITLED_LECTURE = "Untitled recording"

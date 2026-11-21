# Student experience: audit and implementation plan

Read against the code in `academic-ai-backend` and `audaxity_frontend` on 12 November
2026, and against the live `academic_ai` database, not against earlier implementation
reports. Where an earlier report and the code disagree, the code is recorded here.

Companion documents: [SYLLABUS.md](SYLLABUS.md) (syllabus intelligence),
[STUDENT_INTELLIGENCE.md](STUDENT_INTELLIGENCE.md) (the first student layer),
[MASTERY.md](MASTERY.md) (per-topic understanding).

## 1. What already exists and works

Verified by reading the service and model code, and by listing the mounted routes.

| Capability | Where | State |
| --- | --- | --- |
| Authentication | `app/database/dependencies/auth.py`, `app/core/security.py` | JWT bearer, inactive accounts refused, `UserRole` of `student`, `teacher`, `admin` |
| Course access | `CourseService.get_course_for_user` (student enrolled or owning teacher), `get_course` (owning teacher only) | Working and used consistently by every real route |
| Enrolment | `course_students` association table with an index on `student_id` | Working |
| Lecture pipeline | `app/services/lecture_service.py`, `app/ai/speech/transcription.py` | Audio upload and pasted transcript, Whisper segments, status tracking |
| Notes with approval | `app/models/note.py`, `app/api/v1/notes/router.py`, `app/services/material_access.py` | Working. A student sees only `APPROVED` notes, enforced server-side in `authorize_note` |
| Syllabus intelligence | `app/ai/syllabus/*`, `syllabus_document_service.py`, `syllabus_alignment_service.py`, `syllabus_coverage_service.py` | Working: parsing, versions, units, nested topics, embeddings, transcript-evidence alignment, coverage reports |
| Syllabus version continuity | `syllabus_topic_links`, `syllabus_continuity_service.py` | Working: resolves a topic UUID to its successor in a chosen version, transitively |
| RAG | `app/models/rag_chunk.py`, `app/rag/retriever.py`, `app/rag/service.py` | Working: pgvector chunks, hybrid search, `answer_question` returning an answer plus citations |
| AI tutor | `app/services/conversation_service.py`, `app/api/v1/conversations` | Working: threads scoped to their owner, course-scoped RAG grounding, four explanation styles, and citations revalidated against approved notes on every read |
| Practice exams | `app/services/practice_exam_service.py` | Working for MCQs: generation from chosen topics, grading, single-submission guard, repeated-prompt avoidance |
| PYQ intelligence | `app/services/question_paper_service.py`, `app/api/v1/question_papers.py` | Working: upload with SHA-256 dedup, extraction, pgvector topic matching above 0.65, repeat and frequency analysis, per-question AI explanation, file download |
| Flashcards | `app/services/flashcard_service.py` | Working: SM-2, review history with a sequence guard, due queue, generation from notes, lecture or topic |
| Student mastery | `app/services/topic_mastery_service.py`, `mastery_report_service.py`, `question_mapping_service.py` | Working, built in the preceding pass. Question-to-topic mappings with provenance, an explainable model with confidence and evidence, an idempotent replay engine, SM-2 retention, explainable recommendations, student and teacher views |
| Study planner | `app/services/study_plan_service.py` | Working: goals, allocated sessions, completion, replan with optional retargeting |
| Learning activity | `app/services/learning_progress_service.py` | Working for day-by-day activity counts |
| Resource discovery | `app/services/education_resources.py` | Working for the configured providers |
| Frontend design system | `app/audaxity.css` (2,356 lines) | Real and coherent: sand and navy palette on CSS custom properties, Geist Variable, `management-panel`, `management-list`, `course-grid`, `empty-state`, `segmented`, `search-field`, `breadcrumb-button`, breakpoints at 1100, 800 and 640 px, reduced-motion and print rules |

**Modules 3, 5, 6 and 7 of the brief are therefore largely built already**, and modules
4, 8 and 11 are partly built. They must be extended, not rebuilt.

## 2. What partially exists

| Brief | What exists | What is missing |
| --- | --- | --- |
| Module 2, My Learning | Lecture list and notes inside one course workspace tab | No notes library across courses, no bookmarks, no transcript search, no lecture detail page of its own |
| Module 3, AI tutor | Course-scoped grounded answers, four styles | No lecture-scoped or topic-scoped context selection; no "test my understanding", "hints" or "step by step" modes; grounding is not visibly distinguished from general knowledge in the payload |
| Module 4, Exam preparation | MCQ generation, grading, explanations | Only MCQs; difficulty is a property of the **exam**, not the question; no adaptive selection; no timed enforcement; no weak-topic or mixed practice modes |
| Module 8, Study planner | Goals, sessions, replan | No exam schedule entity, no personal tasks outside a goal, no availability model, no adaptation to missed tasks beyond a full replan |
| Module 9, Assessment centre | Practice exams | No mock-test lifecycle: no resume, no mark-for-review, no section navigation, no server-side time expiry, and no separation of personal practice from a formal assessment |
| Module 11, Progress and insights | Day-by-day activity | No accuracy over time, no mastery over time, no difficulty-wise breakdown |

## 3. What is missing entirely

1. **Academic context.** `Course` carries only `name`, `code`, `description`, `teacher_id`
   and `is_active`. `User` carries only identity, role and activity. There is no grade,
   batch, semester, term, subject, target examination or academic period anywhere in the
   schema. Nothing currently distinguishes a Grade 10 subject from a JEE batch from a
   university course. This is the single largest gap, and modules 1, 2, 8, 9 and 11 all
   read from it.
2. **Student home dashboard** (Module 1). No aggregate endpoint and no route. The
   frontend has six routes in total.
3. **Notes library and bookmarks** (Module 2).
4. **Mock tests** (Module 9) as a concept distinct from personal practice.
5. **AI viva** (Module 10). Nothing exists.
6. **Notifications** (Module 12). See the conflict below: what exists is a stub.
7. **Student preferences and profile** (Module 12).
8. **Navigation and information architecture** (section 5 of the brief). Everything a
   student does lives in `routes/course.tsx` → `course-workspace.tsx` behind nine tabs.
   There is no student home, no section grouping, and no breadcrumbs.

## 4. Architectural conflicts found

These are defects in the current tree, not consequences of the new work.

1. **Four placeholder routers are mounted on the production API with no
   authentication.** `app/api/v1/institutions/router.py`, `departments/router.py`,
   `faculty/router.py` and `students/router.py` return hardcoded
   `{"message": "Get students"}` style payloads, take no `Depends(get_current_user)`, and
   their model files — `app/models/institution.py`, `department.py`, `faculty.py`,
   `student.py`, `recording.py` — are **zero bytes**. They expose no data today because
   they read nothing, but they are unauthenticated endpoints that imply features which do
   not exist, which the brief forbids in §14.11 and §14.12.
2. **Notifications are entirely fake.** `app/api/v1/notifications/router.py` returns
   `{"notifications": []}` for every caller with no authentication and no model. Module
   12 must replace it rather than build beside it.
3. **`GET /analytics/student` is a stub** sitting in the same router as the real
   `learning_progress` route, returning `{"data": {}}` unauthenticated.
4. **Two mastery implementations exist, deliberately.**
   `student_progress_service.mastery_level` is the simple earlier estimate behind the
   frozen `student-progress` and `revision-plan` contracts; `topic_mastery` is the deep
   model. Both are intended. The risk is the UI presenting two different numbers for the
   same idea, so the new student experience reads `topic_mastery` and the older endpoints
   stay for compatibility.
5. **Difficulty is per exam, not per question.** `practice_exams.difficulty` is a single
   column. Adaptive practice and difficulty-wise results in modules 4, 9 and 11 need
   per-question difficulty, which is an additive change to the generated payload.
6. **Personal practice is not an assessment.** Every `practice_exams` row is owned by the
   student who generated it. A mock test issued by a teacher, or a formal assessment, has
   no representation. Conflating them would break §14 and the brief's own warning not to
   confuse a practice score with an academic grade.

## 5. Services that will be reused, not rebuilt

| Need | Reused |
| --- | --- |
| Course permission | `CourseService.get_course_for_user` / `get_course` |
| Approved-material access | `material_access.authorize_note`, and the `NoteStatus.APPROVED` filters already in the note and RAG paths |
| Topic scope for a version | `app/ai/syllabus/alignment.topic_scope`, `syllabus_alignment_service.active_version`, `syllabus_coverage_service.checked_version` |
| Version continuity | `syllabus_continuity_service.TopicContinuity` |
| Teaching coverage | `syllabus_coverage_service.course_progress` |
| Retrieval and grounded answers | `app/rag/service.answer_question`, `app/rag/retriever.hybrid_search` |
| LLM provider abstraction, timeouts and fallback | `app/ai/llm/llm_client.llm_client` |
| Spaced repetition | `flashcard_service.sm2` |
| Mastery, evidence and recommendations | `topic_mastery_service`, `mastery_report_service` |
| Activity counts | `learning_progress_service.learning_progress` |

## 6. Models and APIs requiring extension

Additive only. No existing column changes type or meaning.

| Change | Reason |
| --- | --- |
| New `academic_contexts` table, optional `Course.academic_context_id`, optional academic fields on the context | The configurable school / coaching / college abstraction |
| New `student_profiles` table (academic level, learning group, target examination, preferences) | Module 12, and the dashboard's academic context |
| New `student_bookmarks` table | Module 2 |
| New `student_notifications` table, replacing the stub router | Module 12 |
| New `mock_tests` and `mock_test_attempts` tables | Module 9, keeping formal assessment distinct from personal practice |
| New `viva_sessions` and `viva_turns` tables | Module 10 |
| New `student_exams` and `student_tasks` tables | Module 8 |
| `practice_exams.questions` payload gains an optional per-question `difficulty` key | Modules 4, 9, 11. The column stays; the JSONB gains a key, and absent means the exam's difficulty |
| `question_paper` gains attempt support | Module 5 practice |

Contracts that must not change: `GET /courses/{id}/student-progress`,
`/revision-plan`, `/syllabus/continuity`, the syllabus coverage routes, the practice exam
routes, the flashcard routes, the study planner routes, and everything added in
[MASTERY.md](MASTERY.md).

## 7. The academic context abstraction

One table, every academic field optional, so a school subject, a coaching batch and a
university course are the same shape with different fields filled in.

```
academic_contexts(
  id, institution_name, segment, academic_level, learning_group,
  academic_period, target_examination, subject_area, academic_year,
  starts_on, ends_on, metadata, created_at, updated_at
)
```

`segment` is `school`, `coaching`, `college` or `independent`. Everything else is
nullable. Nothing hardcodes a grade range, a semester number, a board or an examination
name: `academic_level` is free text with a label, and `metadata` is JSONB for anything a
segment needs that the columns do not carry.

| Concept | School | Coaching | College |
| --- | --- | --- | --- |
| `segment` | `school` | `coaching` | `college` |
| `academic_level` | "Grade 10" | "JEE Advanced 2027" | "Year 2" |
| `learning_group` | "Section B" | "Weekend batch" | "Section A" |
| `academic_period` | "Term 2" | "Cycle 3" | "Semester 4" |
| `target_examination` | "CBSE Board" | "JEE Advanced" | null |
| `subject_area` | "Mathematics" | "Physics" | "Database Systems" |

A `Course` may point at a context, and so may a student's profile. Neither is required,
so every existing row stays valid and every existing response keeps its shape. This is
the student-side shape only: institutional onboarding, campus and department
administration, bulk faculty management and billing are explicitly out of scope per the
brief, and nothing here blocks them — an `institution_id` can later be added beside
`institution_name` without touching student data.

## 8. Implementation phases

Each phase is complete only when its backend, frontend and tests are done, and the full
suite passes.

| Phase | Content | Depends on |
| --- | --- | --- |
| 0 | **Delivered.** This audit and plan | — |
| 1 | **Delivered.** Academic context; student profile and preferences; real notifications replacing the stub; bookmarks; one aggregated dashboard endpoint; the student application shell, navigation and routes; home dashboard; my courses; notes library; profile | 0 |
| 2 | **Delivered.** Student mastery intelligence ([MASTERY.md](MASTERY.md)) | — |
| 3 | **Delivered.** Exam preparation studio: per-question difficulty, seven question kinds, five practice modes, adaptive difficulty, a plan preview, richer explanations. See the report, section 3a | 1, 2 |
| 4 | PYQ: review of uncertain mappings, paper attempts, topic practice, cross-attempt comparison, evidence-qualified trends | 1, 3 |
| 5 | **Delivered.** Flashcards: decks that hold no schedule, the four-grade rating over the existing SM-2, derived card states, a counted streak, the revision queue. See the report, section 3b | 1 |
| 6 | Study planner: exam schedules, personal tasks, availability, adaptive rescheduling | 1, 2 |
| 7 | Assessment centre and viva: mock test lifecycle distinct from practice, results with mastery impact, AI viva with evaluation | 1, 2, 3 |
| 8 | Insights, responsive and accessibility polish, performance, regression | all |

## 9. Dependencies between features

- Everything student-facing depends on **Phase 1 navigation**, because there is nowhere
  to put a page today.
- The dashboard depends on academic context, mastery, the study planner, activity and
  notifications, which is why it gets **one aggregated endpoint** rather than the eight
  requests a naive dashboard would issue.
- Adaptive practice depends on mastery, and on per-question difficulty.
- Mock test results depend on the mastery engine for their "mastery impact" section, and
  on question-to-topic mappings for topic-wise performance.
- PYQ practice depends on the practice attempt machinery from Phase 3.
- The study planner's intelligent scheduling already reads mastery through
  `revision_topic_priorities`; exam schedules extend it.
- Viva depends on the RAG service for grounding and on mastery for topic selection.

## 10. Rules carried into every phase

From the brief, and from what the audit found:

- Teaching coverage and student mastery stay separate numbers; neither is derived from
  the other, and a taught topic is not an understood one.
- No metric is displayed without the data behind it. An absent measurement reads as
  absent, never as zero and never as a failure.
- Every endpoint checks permission server-side; the frontend is never the authorization.
- No student can read another student's mastery, practice, conversations, bookmarks,
  notifications, plans or papers. No student identifier appears in a student-facing path.
- Topic identifiers from different syllabus versions are never mixed; resolution goes
  through `syllabus_topic_links`.
- AI output is validated before it is persisted, and provider failure is never recorded
  as an academic result.
- No placeholder page, and no control that implies a feature which does not exist. The
  four stub routers found in §4 are either implemented or removed, not left.

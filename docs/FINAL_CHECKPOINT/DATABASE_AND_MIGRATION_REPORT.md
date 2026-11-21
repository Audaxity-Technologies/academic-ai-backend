# Database and migration report

What was applied on 14 November 2026, what it changed, and what was verified against real
PostgreSQL rather than inferred from SQLite.

## 1. The chain

| Revision | Content | State |
| --- | --- | --- |
| `d93c6b4e07a1` | Student experience: academic contexts, profiles, bookmarks, notifications | Applied earlier |
| `e17b5a3c8d42` | Flashcard decks | **Applied now** |
| `f28c4e5a9b13` | Institution core: institutions, settings, memberships | **Applied now** |
| `g39d5e6b0c24` | Academic hierarchy: campuses, departments, years, terms, groups, role assignments | **Applied now** |
| `h4ae6f71d835` | Correct the membership role CHECK constraint | **Created and applied now** |
| `i5bf7a82e946` | Link courses to the institutional hierarchy | **Created and applied now** |

Head and database revision are both `i5bf7a82e946`. No existing migration was rewritten.

## 2. Impact, measured either side

Row counts were captured before and after. **Every pre-existing table has exactly the
count it had before**: 17 users, 8 courses, 10 lectures, 10 notes, 10 transcripts, 70
syllabus topics, 7 units, 2 syllabus documents, 259 syllabus mappings, 22 RAG chunks, 6
enrolments, 2 conversation threads, 4 messages, 1 practice exam.

Ten new tables were created empty: `flashcard_decks`, `institutions`,
`institution_settings`, `institution_memberships`, `campuses`, `departments`,
`academic_years`, `academic_terms`, `academic_groups`, `institution_role_assignments`.

Three columns were added to existing tables, all nullable, with no default and no
backfill:

| Table | Column | Why nullable matters |
| --- | --- | --- |
| `flashcards` | `deck_id` | Every existing card stays unfiled with its schedule untouched |
| `courses` | `institution_id` | A standalone course belonging to no institution is still a valid course |
| `courses` | `academic_group_id` | Same; all 8 pre-existing courses are `NULL` on both |

After migration, `select count(*) from courses where institution_id is not null` returned
**0**. Nothing was backfilled, and legacy standalone courses behave exactly as before.

## 3. The constraint correction, and why it was needed

`f28c4e5a9b13` created:

```sql
CHECK (role IN ('owner', 'administrator'))
```

The ORM had since added `ROLE_MEMBER = "member"`, which every scoped role assignment
depends on: a campus administrator or department head is a `member` whose authority comes
from an `InstitutionRoleAssignment`. Against PostgreSQL, creating one would have been
rejected.

The existing tests could not catch this. They build SQLite tables from the ORM metadata,
so they exercised the model's constraint, not the deployed one. This is the precise case
where "the model was changed" and "the database was changed" are different statements.

`h4ae6f71d835` drops and recreates the constraint. The new one is strictly wider, so
every existing row satisfies it and the table is not rebuilt.

### Verified against real PostgreSQL

Executed against the live database inside a rolled-back transaction:

```
owner          -> ACCEPTED
administrator  -> ACCEPTED
member         -> ACCEPTED
superuser      -> refused (IntegrityError)
institutions left behind: 0
```

The constraint now reads:

```sql
CHECK (role::text = ANY (ARRAY['owner','administrator','member']::text[]))
```

This is a real PostgreSQL verification, not a SQLite inference.

## 4. The course bridge

`i5bf7a82e946` adds `courses.institution_id` and `courses.academic_group_id`, both
nullable, both `ON DELETE SET NULL`.

`SET NULL` rather than `CASCADE` is deliberate and load-bearing: removing an institution
or a group must never delete a course, its lectures, its notes, its syllabus or any
student's mastery. Detaching a course from a hierarchy is an organisational act, not an
academic one.

Why these two columns and nothing more:

* Nothing existing could be reused — there was no column and no association table joining
  `courses` to `institutions` or `academic_groups`.
* `Subject`, `CourseOffering`, `TeacherAssignment` and `StudentEnrollment` were
  considered and rejected: `courses.teacher_id` already expresses teacher assignment and
  `course_students` already expresses student enrolment, so those tables would duplicate
  the engine instead of connecting to it.

## 5. Downgrade

Every revision in this run has a working `downgrade`.

`i5bf7a82e946` drops the two columns; courses keep every academic record and simply stop
belonging to an institution. `h4ae6f71d835` narrows the constraint again, which will fail
if any `member` row exists — correctly, since those rows would have to be resolved
deliberately first. `e17b5a3c8d42` drops decks; cards, reviews and schedules survive,
because none of that lives on a deck.

## 6. What remains unverified

* **Concurrency on the single-current-academic-year rule.** The partial unique index is
  present in `g39d5e6b0c24` and the service unsets the previous current year in the same
  transaction. No concurrent-request test was run, so the behaviour under simultaneous
  writes is reasoned about rather than demonstrated.
* **Scale.** Every figure here comes from a database holding tens of rows. Nothing has
  been profiled against a real institution's volume.

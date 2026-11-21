# Security and permission report

What is enforced, where, and what was proved rather than assumed.

## 1. The two role systems, which are not the same thing

Minutes has a **platform** role on `users` (`student`, `teacher`, `admin`) and an
**institution** role on `institution_memberships` (`owner`, `administrator`, `member`).
They are never substituted for one another. A platform teacher is not an institution
administrator, and an institution owner is not thereby a teacher of any course.

Scoped authority is a third thing again: an `InstitutionRoleAssignment` grants a `member`
authority over one campus, department or group.

| Scoped role | Scope | Sees |
| --- | --- | --- |
| `academic_director` | institution | Everything, read-only — writes are refused by the membership role |
| `campus_admin` | campus | That campus; its departments; its groups |
| `department_head` | department | That department; its groups; the campus it sits in, for context |
| `academic_coordinator` | group | That group **and its descendants**; its campus and department, for context |
| none | — | Nothing institutional |

Two deliberate non-rules, both tested: access never travels **upwards** — a coordinator
for a section does not gain the grade above it or its sibling sections — and a revoked or
suspended assignment grants nothing from the moment it changes, because only
`status = 'active'` rows are read on every request.

## 2. The scoped-list defect, and its fix

Phase 2 granted `ROLE_MEMBER` the `*.read` permissions. Those decide whether a request may
*call* a list endpoint. They were never meant to decide *which rows come back* — that is
what an assignment is for. But `list_campuses` filtered on `institution_id` alone, and
`count_campuses` agreed with it, so a member assigned to one campus received all of them.

`app/services/institution_scope.py` now resolves what a context may see, once per
request, and the repositories apply it as a `WHERE ... IN` filter. Because the filter is
in the query, unauthorised rows are excluded **before** `LIMIT`, `OFFSET` and `COUNT`.

This matters more than it sounds. Filtering after the fact would leave four ways back in,
and each is covered by a test:

| Way back in | Test |
| --- | --- |
| A later page | `test_pagination_cannot_surface_an_unauthorised_row` |
| The total | `test_a_campus_admin_lists_only_their_campus` asserts `total == 1` |
| A filter naming the resource | `test_an_explicit_campus_filter_cannot_reach_another_campus` |
| A status filter | `test_a_status_filter_cannot_widen_the_scope` |
| The group tree | `test_the_group_tree_contains_only_visible_nodes` |
| Enumerating children of a hidden parent | `test_child_listing_refuses_a_parent_the_caller_cannot_see` |

An empty allowed-set is applied as an impossible `IN ()` rather than skipped. A member
with no scope must see **nothing**, not everything — which is the bug in miniature.

Role assignments are scoped too: an institution-wide caller sees all of them, anyone else
sees only their own, so the institution's role map is not readable from inside one campus.

## 3. Academic years and terms are deliberately not scoped

They carry no campus, department or group — they are the institution's calendar, the same
for everyone in it. There is no scope to filter them by, and withholding them from a
member would conceal reference data rather than protect anything. This is a decision, not
an oversight, and it is recorded here so it is reviewable.

## 4. Tenant isolation

Every institutional route resolves a `TenantContext` first: the institution must exist and
be active, the caller must hold a membership, and that membership must be active. A
client-supplied `X-Institution-Id` is never trusted on its own — it only names which
institution to check the caller against.

Proven over HTTP against the running server, with three seeded institutions:

* another institution's owner is refused the school's campuses — **403/404**
* another institution's owner is refused the school's academic overview — **403/404**
* a plain member cannot read the membership roll — **403**
* an unscoped member's campus list is empty, not the whole institution — **200, total 0**
* an anonymous caller is refused — **401/403**
* an unknown institution is refused cleanly, and a malformed header is rejected — **400**

## 5. Student privacy

Institution administrators and teachers get **no** route to a student's private work. The
institutional aggregate reads `topic_mastery` and nothing else — never AI tutor
conversations, bookmarks, flashcard decks, study plans or saved notes.

Cohort aggregates are withheld below **five assessed students**
(`institution_academic_service.MIN_COHORT`), because an average over four is four
students' records wearing an average's clothes. The sample size is always reported, so a
figure is never read as describing more students than it does. The teacher-facing mastery
view keeps its own floor of three (`mastery_report_service.MIN_COHORT`) for a single
course they own.

Student-facing routes take no student identifier at all — every query is built from the
token holder's id — so there is no URL to edit to read another student's work. A test
asserts this of the router itself.

## 6. Material and file access

Unchanged and still enforced: a student sees a note only if they are enrolled in its
course **and** the teacher approved it, applied in SQL in `visible_notes` and again in
`resolve_target`, so no filter combination returns a draft. Bookmarks re-check permission
on every read, so a bookmark cannot reach a note that was later withdrawn. Practice-exam
retrieval revalidates cited lectures and returns 410 when one is no longer published.

## 7. RAG and retrieval

The AI tutor's retrieval is scoped to the thread's course, and citations are revalidated
against approved notes on every read — a message citing a withdrawn lecture is replaced
rather than shown. This was already the case and was not weakened.

**Not yet verified:** retrieval isolation has not been exercised with two institutions
holding courses with similar content. The scoping is by course, which is the correct
boundary, but the institutional case has not been demonstrated end to end.

## 8. What was found correct and left alone

* Self-escalation through role assignment is already impossible: the route requires
  `role.assign`, which only `owner` and `administrator` hold, and a campus administrator
  is a `member`.
* Cross-institution scope references in an assignment are already validated.
* `AcademicGroup.academic_term_id` exists and is validated.

## 9. One gap closed

`assign_scoped_role` returned "User does not have an active membership" while checking
only that a membership *existed*. A suspended member could therefore be granted a role
that would take effect the moment their membership was restored. It now refuses with 409,
and a test holds it.

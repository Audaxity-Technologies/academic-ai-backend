"""Create clearly-labelled demonstration data for Minutes.

Idempotent: every row is looked up before it is created, so running this twice changes
nothing the second time. It never deletes, never rewrites real data, and never touches a
row it did not create — every demonstration record carries the `DEMO_TAG` in its name or
a `demo` slug prefix, so what is synthetic is obvious on screen and in the database.

It seeds the three education segments the product is built for, so a demonstration can
show one engine serving all three:

* **Demo Public School** — campus, grade, section, subject, teacher, students.
* **Demo Competitive Academy** — coaching programme, batch, subject, faculty, students.
* **Demo State College** — campus, department, academic year, semester, section, course.

Run it with the backend's own environment:

    python -m scripts.seed_demo

These are local development credentials. They must be changed before any deployment.
"""
import sys
from datetime import date
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.constants import UserRole  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.database.database import engine  # noqa: E402
from app.models.academic_structure import (  # noqa: E402
    STATUS_ACTIVE as STRUCTURE_ACTIVE,
    AcademicGroup,
    AcademicTerm,
    AcademicYear,
    Campus,
    Department,
)
from app.models.course import Course  # noqa: E402
from app.models.institution import (  # noqa: E402
    MEMBERSHIP_ACTIVE,
    ROLE_MEMBER,
    ROLE_OWNER,
    STATUS_ACTIVE,
    Institution,
    InstitutionMembership,
    InstitutionSettings,
)
from app.models.user import User  # noqa: E402
from seed_demo_lectures import seed_lectures  # noqa: E402

DEMO_TAG = "Demo"
# Local development credentials only. Change before deploying anywhere.
DEMO_PASSWORD = "MinutesDemo!2026"


# An earlier run of this script used the `.test` TLD, which the API's own email
# validation refuses, so those accounts could be created but never signed in to. The
# seed repairs them in place rather than leaving unusable demo accounts behind.
LEGACY_DOMAINS = {
    "demo-school.test": "demo-school.example",
    "demo-coaching.test": "demo-coaching.example",
    "demo-college.test": "demo-college.example",
}


def repair_legacy_emails(db: Session) -> int:
    repaired = 0
    for old_domain, new_domain in LEGACY_DOMAINS.items():
        for user in db.scalars(select(User).where(User.email.like(f"%@{old_domain}"))):
            user.email = user.email.replace(f"@{old_domain}", f"@{new_domain}")
            repaired += 1
    if repaired:
        db.flush()
    return repaired


def ensure_user(db: Session, email: str, name: str, role: UserRole) -> User:
    user = db.scalar(select(User).where(User.email == email))
    if user:
        return user
    user = User(email=email, full_name=name, role=role,
                password_hash=hash_password(DEMO_PASSWORD), is_active=True)
    db.add(user)
    db.flush()
    return user


def ensure_institution(db: Session, slug: str, name: str, kind: str,
                       owner: User) -> Institution:
    institution = db.scalar(select(Institution).where(Institution.slug == slug))
    if not institution:
        institution = Institution(name=name, slug=slug, institution_type=kind,
                                  status=STATUS_ACTIVE,
                                  description=f"{DEMO_TAG} data for demonstrations.")
        db.add(institution)
        db.flush()
    if not db.scalar(select(InstitutionSettings).where(
            InstitutionSettings.institution_id == institution.id)):
        db.add(InstitutionSettings(institution_id=institution.id))
    ensure_membership(db, institution, owner, ROLE_OWNER)
    return institution


def ensure_membership(db: Session, institution: Institution, user: User,
                      role: str) -> InstitutionMembership:
    membership = db.scalar(select(InstitutionMembership).where(
        InstitutionMembership.institution_id == institution.id,
        InstitutionMembership.user_id == user.id))
    if membership:
        return membership
    membership = InstitutionMembership(institution_id=institution.id, user_id=user.id,
                                       role=role, status=MEMBERSHIP_ACTIVE)
    db.add(membership)
    db.flush()
    return membership


def ensure_campus(db: Session, institution: Institution, name: str) -> Campus:
    campus = db.scalar(select(Campus).where(Campus.institution_id == institution.id,
                                            Campus.name == name))
    if campus:
        return campus
    campus = Campus(institution_id=institution.id, name=name,
                    status=STRUCTURE_ACTIVE)
    db.add(campus)
    db.flush()
    return campus


def ensure_department(db: Session, institution: Institution, campus: Campus,
                      name: str) -> Department:
    found = db.scalar(select(Department).where(
        Department.institution_id == institution.id, Department.name == name))
    if found:
        return found
    found = Department(institution_id=institution.id, campus_id=campus.id, name=name,
                       status=STRUCTURE_ACTIVE)
    db.add(found)
    db.flush()
    return found


def ensure_year(db: Session, institution: Institution, name: str,
                start: date, end: date) -> AcademicYear:
    year = db.scalar(select(AcademicYear).where(
        AcademicYear.institution_id == institution.id, AcademicYear.name == name))
    if year:
        return year
    year = AcademicYear(institution_id=institution.id, name=name, start_date=start,
                        end_date=end, status=STRUCTURE_ACTIVE, is_current=True)
    db.add(year)
    db.flush()
    return year


def ensure_term(db: Session, institution: Institution, year: AcademicYear, name: str,
                start: date, end: date) -> AcademicTerm:
    term = db.scalar(select(AcademicTerm).where(
        AcademicTerm.academic_year_id == year.id, AcademicTerm.name == name))
    if term:
        return term
    term = AcademicTerm(institution_id=institution.id, academic_year_id=year.id,
                        name=name, start_date=start, end_date=end,
                        status=STRUCTURE_ACTIVE)
    db.add(term)
    db.flush()
    return term


def ensure_group(db: Session, institution: Institution, name: str, group_type: str,
                 *, campus=None, department=None, year=None, term=None,
                 parent=None) -> AcademicGroup:
    group = db.scalar(select(AcademicGroup).where(
        AcademicGroup.institution_id == institution.id, AcademicGroup.name == name))
    if group:
        return group
    group = AcademicGroup(
        institution_id=institution.id, name=name, group_type=group_type,
        campus_id=campus.id if campus else None,
        department_id=department.id if department else None,
        academic_year_id=year.id if year else None,
        academic_term_id=term.id if term else None,
        parent_group_id=parent.id if parent else None,
        status=STRUCTURE_ACTIVE)
    db.add(group)
    db.flush()
    return group


def ensure_course(db: Session, code: str, name: str, teacher: User,
                  institution: Institution, group: AcademicGroup,
                  students: list[User]) -> Course:
    course = db.scalar(select(Course).where(Course.code == code))
    if not course:
        course = Course(name=name, code=code, teacher_id=teacher.id, is_active=True,
                        description=f"{DEMO_TAG} course for demonstrations.")
        db.add(course)
        db.flush()
    # Attach to the hierarchy. Both columns are nullable, so this is additive to an
    # existing course rather than a precondition of having one.
    course.institution_id = institution.id
    course.academic_group_id = group.id
    enrolled = {student.id for student in course.students}
    for student in students:
        if student.id not in enrolled:
            course.students.append(student)
    db.flush()
    return course


def seed_school(db: Session) -> dict:
    owner = ensure_user(db, "principal@demo-school.example",
                        "Demo Principal", UserRole.TEACHER)
    teacher = ensure_user(db, "teacher@demo-school.example",
                          "Demo School Teacher", UserRole.TEACHER)
    students = [ensure_user(db, f"student{index}@demo-school.example",
                            f"Demo School Student {index}", UserRole.STUDENT)
                for index in range(1, 6)]
    institution = ensure_institution(db, "demo-public-school",
                                     f"{DEMO_TAG} Public School", "school", owner)
    ensure_membership(db, institution, teacher, ROLE_MEMBER)
    for student in students:
        ensure_membership(db, institution, student, ROLE_MEMBER)
    campus = ensure_campus(db, institution, "Main Campus")
    year = ensure_year(db, institution, "2026-27", date(2026, 4, 1), date(2027, 3, 31))
    term = ensure_term(db, institution, year, "Term 2",
                       date(2026, 10, 1), date(2027, 3, 31))
    grade = ensure_group(db, institution, "Grade 10", "grade",
                         campus=campus, year=year, term=term)
    section = ensure_group(db, institution, "Grade 10 - Section B", "section",
                           campus=campus, year=year, term=term, parent=grade)
    course = ensure_course(db, "DEMO-SCH-MATH", f"{DEMO_TAG} Mathematics",
                           teacher, institution, section, students)
    return {"institution": institution, "owner": owner, "teacher": teacher,
            "students": students, "course": course}


def seed_coaching(db: Session) -> dict:
    owner = ensure_user(db, "director@demo-coaching.example",
                        "Demo Academy Director", UserRole.TEACHER)
    faculty = ensure_user(db, "faculty@demo-coaching.example",
                          "Demo Physics Faculty", UserRole.TEACHER)
    students = [ensure_user(db, f"aspirant{index}@demo-coaching.example",
                            f"Demo Aspirant {index}", UserRole.STUDENT)
                for index in range(1, 6)]
    institution = ensure_institution(db, "demo-competitive-academy",
                                     f"{DEMO_TAG} Competitive Academy", "coaching",
                                     owner)
    ensure_membership(db, institution, faculty, ROLE_MEMBER)
    for student in students:
        ensure_membership(db, institution, student, ROLE_MEMBER)
    campus = ensure_campus(db, institution, "City Centre")
    year = ensure_year(db, institution, "2026 Cycle", date(2026, 1, 1),
                       date(2026, 12, 31))
    programme = ensure_group(db, institution, "JEE Advanced 2027", "programme",
                             campus=campus, year=year)
    batch = ensure_group(db, institution, "Weekend Batch A", "batch",
                         campus=campus, year=year, parent=programme)
    course = ensure_course(db, "DEMO-COA-PHY", f"{DEMO_TAG} Physics",
                           faculty, institution, batch, students)
    return {"institution": institution, "owner": owner, "teacher": faculty,
            "students": students, "course": course}


def seed_college(db: Session) -> dict:
    owner = ensure_user(db, "registrar@demo-college.example",
                        "Demo Registrar", UserRole.TEACHER)
    faculty = ensure_user(db, "professor@demo-college.example",
                          "Demo Professor", UserRole.TEACHER)
    students = [ensure_user(db, f"undergrad{index}@demo-college.example",
                            f"Demo Undergraduate {index}", UserRole.STUDENT)
                for index in range(1, 6)]
    institution = ensure_institution(db, "demo-state-college",
                                     f"{DEMO_TAG} State College", "college", owner)
    ensure_membership(db, institution, faculty, ROLE_MEMBER)
    for student in students:
        ensure_membership(db, institution, student, ROLE_MEMBER)
    campus = ensure_campus(db, institution, "North Campus")
    department = ensure_department(db, institution, campus, "Computer Science")
    year = ensure_year(db, institution, "2026-27", date(2026, 7, 1), date(2027, 6, 30))
    term = ensure_term(db, institution, year, "Semester 4",
                       date(2027, 1, 1), date(2027, 6, 30))
    section = ensure_group(db, institution, "CS Year 2 - Section A", "section",
                           campus=campus, department=department, year=year, term=term)
    course = ensure_course(db, "DEMO-COL-DBMS", f"{DEMO_TAG} Database Systems",
                           faculty, institution, section, students)
    return {"institution": institution, "owner": owner, "teacher": faculty,
            "students": students, "course": course}


def main() -> None:
    with Session(engine) as db:
        repaired = repair_legacy_emails(db)
        if repaired:
            print(f"Repaired {repaired} demo account(s) that used an unusable domain.")
        school = seed_school(db)
        coaching = seed_coaching(db)
        college = seed_college(db)
        db.commit()
        lectures = seed_lectures(db, coaching["course"])
        db.commit()

        print("Minutes demonstration data is ready.")
        print(f"All demo accounts use the password: {DEMO_PASSWORD}")
        print("These are local development credentials. Change them before deploying.")
        print()
        for label, seeded in (("School", school), ("Coaching", coaching),
                              ("College", college)):
            institution = seeded["institution"]
            print(f"{label}: {institution.name}")
            print(f"  institution_id : {institution.id}")
            print(f"  owner          : {seeded['owner'].email}")
            print(f"  teacher        : {seeded['teacher'].email}")
            print(f"  student        : {seeded['students'][0].email} "
                  f"(+{len(seeded['students']) - 1} more)")
            print(f"  course         : {seeded['course'].code} "
                  f"({seeded['course'].id})")
            print()
        print("Coaching demo lectures:")
        print("\n".join(lectures))


if __name__ == "__main__":
    main()

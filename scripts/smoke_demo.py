"""End-to-end smoke test against a running Minutes backend.

Exercises the journeys a demonstration actually walks, over HTTP, as the real users:
institution visibility, teacher course access, student course access, and the tenant and
scope boundaries between them. It asserts rather than prints, and it changes nothing that
the demo seed did not already create.

    python -m scripts.seed_demo
    python -m uvicorn app.main:app --port 8099
    python -m scripts.smoke_demo --base http://127.0.0.1:8099
"""
import argparse
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PASSWORD = "MinutesDemo!2026"
PASSES: list[str] = []
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSES.append(name)
        print(f"  PASS  {name}")
    else:
        FAILURES.append(f"{name}: {detail}")
        print(f"  FAIL  {name} {detail}")


def login(client: httpx.Client, email: str) -> str | None:
    response = client.post("/api/v1/auth/login",
                           json={"email": email, "password": PASSWORD})
    if response.status_code != 200:
        return None
    body = response.json()
    return body.get("access_token") or body.get("token")


def headers(token: str, institution_id: str | None = None) -> dict:
    found = {"Authorization": f"Bearer {token}"}
    if institution_id:
        found["X-Institution-Id"] = institution_id
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8099")
    args = parser.parse_args()
    # follow_redirects: FastAPI 307s between the slash and no-slash forms.
    client = httpx.Client(base_url=args.base, timeout=30.0,
                          follow_redirects=True)

    print("Scenario 0: the service is up")
    check("health endpoint responds", client.get("/api/v1/health/").status_code == 200)

    print("\nScenario A: institution setup is visible to its owner")
    school_owner = login(client, "principal@demo-school.example")
    check("school owner signs in", school_owner is not None)
    if not school_owner:
        return report()

    # Find the school from the owner's own memberships rather than a guessed id.
    memberships = client.get("/api/v1/institutions", headers=headers(school_owner))
    check("owner can list their institutions", memberships.status_code == 200,
          f"status {memberships.status_code}")
    payload = memberships.json() if memberships.status_code == 200 else []
    rows = payload.get("items", payload) if isinstance(payload, dict) else payload
    school_id = None
    for row in rows or []:
        candidate = row.get("institution_id") or row.get("id")
        name = row.get("name") or (row.get("institution") or {}).get("name", "")
        if candidate and ("School" in str(name) or row.get("institution_type") == "school"):
            school_id = str(candidate)
            break
    if not school_id and rows:
        school_id = str(rows[0].get("institution_id") or rows[0].get("id"))
    check("school institution resolved", school_id is not None)
    if not school_id:
        return report()

    structure = client.get(f"/api/v1/institutions/{school_id}/campuses",
                           headers=headers(school_owner, school_id))
    check("owner reads campuses", structure.status_code == 200,
          f"status {structure.status_code}")
    groups = client.get(f"/api/v1/institutions/{school_id}/groups",
                        headers=headers(school_owner, school_id))
    check("owner reads academic groups", groups.status_code == 200,
          f"status {groups.status_code}")

    print("\nScenario D: institutional academic visibility")
    overview = client.get(f"/api/v1/institutions/{school_id}/academics/overview",
                          headers=headers(school_owner, school_id))
    check("academic overview responds", overview.status_code == 200,
          f"status {overview.status_code}")
    if overview.status_code == 200:
        data = overview.json()
        check("overview reports structure", data["structure"]["courses"] >= 1,
              str(data["structure"]))
        check("teaching and mastery are separate blocks",
              "teaching" in data and "mastery" in data)
        check("mastery is withheld honestly when there is no evidence",
              data["mastery"]["has_evidence"] is False
              and data["mastery"]["note"] is not None,
              str(data["mastery"])[:120])
        check("cohort floor is stated", data["minimum_cohort"] >= 5)

    courses = client.get(f"/api/v1/institutions/{school_id}/academics/courses",
                         headers=headers(school_owner, school_id))
    check("institution courses list responds", courses.status_code == 200,
          f"status {courses.status_code}")
    if courses.status_code == 200:
        items = courses.json()["items"]
        check("the seeded course is attached to a group",
              any(item["academic_group"] for item in items), str(items)[:160])

    print("\nScenario B: the teacher sees their own course")
    teacher = login(client, "teacher@demo-school.example")
    check("teacher signs in", teacher is not None)
    if teacher:
        mine = client.get("/api/v1/courses/", headers=headers(teacher))
        check("teacher lists courses", mine.status_code == 200,
              f"status {mine.status_code}")
        if mine.status_code == 200:
            codes = [item["code"] for item in mine.json()]
            check("teacher sees their demo course", "DEMO-SCH-MATH" in codes,
                  str(codes))

    print("\nScenario C: the student sees the course they are enrolled in")
    student = login(client, "student1@demo-school.example")
    check("student signs in", student is not None)
    if student:
        mine = client.get("/api/v1/courses/", headers=headers(student))
        check("student lists courses", mine.status_code == 200,
              f"status {mine.status_code}")
        if mine.status_code == 200:
            codes = [item["code"] for item in mine.json()]
            check("student sees their enrolled course", "DEMO-SCH-MATH" in codes,
                  str(codes))
        dashboard = client.get("/api/v1/student/dashboard", headers=headers(student))
        check("student dashboard responds", dashboard.status_code == 200,
              f"status {dashboard.status_code}")
        if dashboard.status_code == 200:
            body = dashboard.json()
            check("dashboard reports absence rather than a fabricated score",
                  body["progress"]["has_evidence"] is False
                  and body["progress"]["totals"]["average_estimated_mastery"] is None,
                  str(body["progress"]["totals"]))

    print("\nScenario E: tenant and permission isolation")
    college_owner = login(client, "registrar@demo-college.example")
    check("college registrar signs in", college_owner is not None)
    if college_owner:
        crossed = client.get(f"/api/v1/institutions/{school_id}/campuses",
                             headers=headers(college_owner, school_id))
        check("another institution's owner is refused",
              crossed.status_code in (403, 404), f"status {crossed.status_code}")
        crossed_overview = client.get(
            f"/api/v1/institutions/{school_id}/academics/overview",
            headers=headers(college_owner, school_id))
        check("cross-tenant academic overview is refused",
              crossed_overview.status_code in (403, 404),
              f"status {crossed_overview.status_code}")
    if student:
        as_student = client.get(f"/api/v1/institutions/{school_id}/academics/people",
                                headers=headers(student, school_id))
        check("a plain member cannot read the membership roll",
              as_student.status_code == 403, f"status {as_student.status_code}")
        scoped = client.get(f"/api/v1/institutions/{school_id}/campuses",
                            headers=headers(student, school_id))
        check("an unscoped member's campus list is empty, not the whole institution",
              scoped.status_code == 200 and scoped.json()["total"] == 0,
              f"status {scoped.status_code} body {scoped.text[:120]}")
    anonymous = client.get(f"/api/v1/institutions/{school_id}/academics/overview")
    check("an anonymous caller is refused",
          anonymous.status_code in (401, 403), f"status {anonymous.status_code}")

    print("\nScenario F: failure handling")
    if school_owner:
        missing = client.get(
            "/api/v1/institutions/00000000-0000-0000-0000-000000000000/campuses",
            headers=headers(school_owner,
                            "00000000-0000-0000-0000-000000000000"))
        check("an unknown institution is refused cleanly",
              missing.status_code in (403, 404), f"status {missing.status_code}")
        malformed = client.get(f"/api/v1/institutions/{school_id}/campuses",
                               headers={"Authorization": f"Bearer {school_owner}",
                                        "X-Institution-Id": "not-a-uuid"})
        check("a malformed institution header is rejected",
              malformed.status_code == 400, f"status {malformed.status_code}")

    return report()


def report() -> int:
    print(f"\n{len(PASSES)} passed, {len(FAILURES)} failed")
    for failure in FAILURES:
        print(f"  - {failure}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())

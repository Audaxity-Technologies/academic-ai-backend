"""Give the coaching course a real unit, so the product can be used rather than toured.

The existing demo seeds one note about quadratic equations. That is enough to show the
notes reader working; it is not enough to *study* from, and every student-facing feature
here — revision, practice selection, the syllabus view, combined notes — only means
anything across several lectures that build on each other.

So this writes one coherent JEE unit, Rotational Motion, as four lectures in the order a
coaching institute would teach them. Each note uses the full format: sections, formulas,
a diagram, definitions, worked examples, what the teacher stressed, and the mistakes that
cost marks. Lecture four depends on one and three, which is the point — a unit you can
only revise properly by reading it together.

The physics is standard JEE Main/Advanced syllabus material. Nothing here is a claim
about any student's performance: these are teaching materials, and no mastery, answer or
score is fabricated.

Idempotent. Re-running updates the notes in place rather than duplicating them.

    .venv/Scripts/python.exe -m scripts.seed_jee_physics
"""
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.constants import (  # noqa: E402
    LectureSourceType, LectureStatus, NoteStatus,
)
from app.database.database import engine  # noqa: E402
from app.models.course import Course  # noqa: E402
from app.models.lecture import Lecture  # noqa: E402
from app.models.note import Note  # noqa: E402

COURSE_CODE = "DEMO-COA-PHY"

# --- The unit ---------------------------------------------------------------------------

MOMENT_OF_INERTIA = {
    "title": "Moment of inertia",
    "summary": "Mass resists a push; moment of inertia resists a twist. The same body "
               "has different moments of inertia about different axes, which is why the "
               "axis must be stated before the number means anything.",
    "learning_objectives": [
        "Compute moment of inertia for point masses and standard rigid bodies",
        "Apply the parallel and perpendicular axis theorems",
        "Explain why I depends on the axis and not only on the body",
    ],
    "sections": [
        {
            "heading": "What moment of inertia measures",
            "explanation": "In straight-line motion, mass tells you how hard it is to "
                           "change a body's velocity. In rotation, the same role is "
                           "played by the moment of inertia, I. The difference is that "
                           "mass is a property of the body alone, while I depends on "
                           "how that mass is distributed about the axis you rotate "
                           "around. Mass far from the axis counts far more, because "
                           "the distance enters squared.",
            "formulas": ["I = \\sum m_i r_i^2", "I = \\int r^2 \\, dm"],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph TD\n"
                    "  A[\"Rigid body\"] --> B{\"Mass distribution\"}\n"
                    "  B -->|\"close to axis\"| C[\"Small I - easy to spin\"]\n"
                    "  B -->|\"far from axis\"| D[\"Large I - hard to spin\"]\n"
                    "  C --> E[\"Same body, different axis, different I\"]\n"
                    "  D --> E"
                ),
            },
            "definitions": [
                {"term": "Moment of inertia",
                 "definition": "The sum of m r^2 over the body, measuring resistance "
                               "to angular acceleration about a stated axis"},
                {"term": "Radius of gyration",
                 "definition": "k, where I = Mk^2: the distance from the axis at which "
                               "the whole mass could sit and give the same I"},
            ],
            "examples": [
                {"description": "Why the axis must be named",
                 "illustration": "A uniform rod of mass M and length L has I = ML^2/12 "
                                 "about its centre, but ML^2/3 about one end — four "
                                 "times larger, for the same rod"},
            ],
            "instructor_emphasis": [
                "Never write a moment of inertia without saying which axis it is "
                "about. A bare number is meaningless and examiners do not award it.",
            ],
            "common_misconceptions": [
                "That a heavier body always has the larger moment of inertia. A light "
                "ring can beat a heavy disc of the same radius, because all of the "
                "ring's mass sits at the maximum distance.",
            ],
        },
        {
            "heading": "Standard bodies worth memorising",
            "explanation": "Examiners expect a small set of results on sight, because "
                           "deriving them costs time you do not have. Learn them as a "
                           "family: for the same mass and radius, a ring has the "
                           "largest I, then a disc, then a solid sphere, because that "
                           "is the order in which mass moves inward. Noticing the "
                           "pattern is faster than memorising six unrelated fractions.",
            "formulas": [
                "I_{\\text{ring}} = MR^2",
                "I_{\\text{disc}} = \\tfrac{1}{2}MR^2",
                "I_{\\text{sphere}} = \\tfrac{2}{5}MR^2",
                "I_{\\text{shell}} = \\tfrac{2}{3}MR^2",
                "I_{\\text{rod, centre}} = \\tfrac{1}{12}ML^2",
            ],
            "definitions": [
                {"term": "Hollow versus solid",
                 "definition": "A hollow body always has the larger I for equal M and "
                               "R, because its mass sits further out"},
            ],
            "examples": [
                {"description": "Reading the order off the fractions",
                 "illustration": "Ring 1, shell 2/3, disc 1/2, sphere 2/5 — strictly "
                                 "decreasing as mass moves toward the axis"},
            ],
            "instructor_emphasis": [
                "If you remember only the ordering — ring, shell, disc, sphere — you "
                "can rule out two or three options in a multiple-choice question "
                "before computing anything.",
            ],
            "common_misconceptions": [
                "That the rod formula ML^2/12 works about any axis. It is specifically "
                "about the perpendicular axis through the centre.",
            ],
        },
        {
            "heading": "The two theorems",
            "explanation": "The parallel axis theorem shifts a known I to a parallel "
                           "axis a distance d away, and it only ever increases I, "
                           "because the centre of mass axis is always the easiest to "
                           "spin about. The perpendicular axis theorem applies to flat "
                           "laminae only, and relates the axis out of the plane to two "
                           "in it. Most errors come from using the second on a solid "
                           "body, where it simply does not hold.",
            "formulas": [
                "I = I_{cm} + Md^2",
                "I_z = I_x + I_y \\quad \\text{(planar bodies only)}",
            ],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph TD\n"
                    "  A[\"Need I about a new axis\"] --> B{\"Is the body flat?\"}\n"
                    "  B -->|\"no\"| C[\"Parallel axis only\"]\n"
                    "  B -->|\"yes\"| D{\"Axis in the plane?\"}\n"
                    "  D -->|\"out of plane\"| E[\"Perpendicular axis theorem\"]\n"
                    "  D -->|\"parallel shift\"| C\n"
                    "  C --> F[\"I = Icm + Md^2\"]"
                ),
            },
            "definitions": [
                {"term": "Parallel axis theorem",
                 "definition": "I = I_cm + Md^2 for any axis parallel to one through "
                               "the centre of mass"},
            ],
            "examples": [
                {"description": "Rod about its end, from the centre result",
                 "illustration": "I = ML^2/12 + M(L/2)^2 = ML^2/12 + ML^2/4 = ML^2/3, "
                                 "which is the end-axis result without a new integral"},
            ],
            "instructor_emphasis": [
                "The perpendicular axis theorem is for laminae only. Applying it to a "
                "sphere or a cylinder is the single most common wrong line in this "
                "chapter.",
            ],
            "common_misconceptions": [
                "That d in the parallel axis theorem is measured from anywhere "
                "convenient. It is the distance from the centre of mass axis, and no "
                "other.",
            ],
        },
    ],
    "questions_and_answers": [
        {"question": "Why does a ring have a larger moment of inertia than a disc of "
                     "the same mass and radius?",
         "answer": "Every part of the ring sits at distance R from the axis, while the "
                   "disc has mass spread from 0 to R. Since I weights mass by r^2, "
                   "moving mass inward lowers I: MR^2 against MR^2/2."},
        {"question": "Can the parallel axis theorem ever decrease I?",
         "answer": "No. Md^2 is non-negative, so shifting away from the centre of mass "
                   "axis can only increase I. The centre of mass axis is always the "
                   "minimum."},
    ],
    "revision_summary": "I = sum of m r^2, always about a stated axis. Ring > shell > "
                        "disc > sphere for equal M and R. Parallel axis adds Md^2 and "
                        "only increases I; perpendicular axis is for flat bodies only.",
}

TORQUE = {
    "title": "Torque and angular acceleration",
    "summary": "Torque is to rotation what force is to translation, and tau = I alpha "
               "is Newton's second law wearing different clothes. The hard part is "
               "never the formula; it is choosing the axis and getting the sign right.",
    "learning_objectives": [
        "Compute torque as a cross product and determine its sense",
        "Apply tau = I alpha to rigid body problems",
        "Combine rotational and translational equations for connected systems",
    ],
    "sections": [
        {
            "heading": "Torque as a turning effect",
            "explanation": "A force applied to a body that can rotate produces a "
                           "torque, and only the component perpendicular to the "
                           "position vector contributes. This is why pushing a door "
                           "near its hinge achieves nothing and pushing at the handle, "
                           "perpendicular to the door, works best. The magnitude is "
                           "rF sin(theta), which is the force times the perpendicular "
                           "distance from the axis to the line of action.",
            "formulas": [
                "\\vec{\\tau} = \\vec{r} \\times \\vec{F}",
                "\\tau = rF\\sin\\theta",
            ],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph LR\n"
                    "  A[\"Force applied\"] --> B{\"Angle to r\"}\n"
                    "  B -->|\"0 or 180 deg\"| C[\"No torque\"]\n"
                    "  B -->|\"90 deg\"| D[\"Maximum torque rF\"]\n"
                    "  B -->|\"other\"| E[\"rF sin theta\"]"
                ),
            },
            "definitions": [
                {"term": "Lever arm",
                 "definition": "The perpendicular distance from the axis to the line "
                               "of action of the force, r sin(theta)"},
                {"term": "Couple",
                 "definition": "Two equal and opposite forces whose lines differ, "
                               "giving pure torque with no net force"},
            ],
            "examples": [
                {"description": "A force that does nothing",
                 "illustration": "A force directed straight at the axis has theta = 0, "
                                 "so sin(theta) = 0 and the torque vanishes however "
                                 "hard you push"},
            ],
            "instructor_emphasis": [
                "Torque is defined about a point or axis, never on its own. Changing "
                "the axis changes the torque, and a question that does not state one "
                "is incomplete.",
            ],
            "common_misconceptions": [
                "That a larger force always gives a larger torque. A big force through "
                "the axis gives zero, and a small force at a long lever arm beats it.",
            ],
        },
        {
            "heading": "The rotational second law",
            "explanation": "Net torque equals moment of inertia times angular "
                           "acceleration, which mirrors F = ma exactly. In problems "
                           "with a pulley that has mass, you can no longer assume equal "
                           "tension on both sides: it is precisely the difference in "
                           "tensions that supplies the torque to spin the pulley up.",
            "formulas": [
                "\\tau_{net} = I\\alpha",
                "a = \\alpha R \\quad \\text{(no slipping)}",
            ],
            "definitions": [
                {"term": "Angular acceleration",
                 "definition": "alpha, the rate of change of angular velocity, in "
                               "rad/s^2"},
            ],
            "examples": [
                {"description": "Massive pulley, two blocks",
                 "illustration": "For masses m1 > m2 over a pulley of inertia I and "
                                 "radius R: a = (m1 - m2)g / (m1 + m2 + I/R^2). The "
                                 "I/R^2 term is the pulley resisting the motion"},
            ],
            "instructor_emphasis": [
                "The moment a pulley is given mass, the tensions on its two sides stop "
                "being equal. Students who carry over the massless-pulley habit lose "
                "the whole question.",
            ],
            "common_misconceptions": [
                "That a = alpha R holds always. It is the rolling-without-slipping "
                "condition, and on a slipping surface it fails.",
            ],
        },
    ],
    "questions_and_answers": [
        {"question": "Why are the two tensions unequal across a pulley with mass?",
         "answer": "The pulley needs a net torque to acquire angular acceleration, and "
                   "that torque is (T1 - T2)R. If the tensions were equal the net "
                   "torque would be zero and the pulley could never spin up."},
    ],
    "revision_summary": "tau = r x F, magnitude rF sin(theta), always about a stated "
                        "axis. tau_net = I alpha. A pulley with mass has unequal "
                        "tensions and contributes I/R^2 to the effective inertia.",
}

ANGULAR_MOMENTUM = {
    "title": "Angular momentum and its conservation",
    "summary": "Angular momentum is conserved whenever no external torque acts, and "
               "that single sentence solves problems that would otherwise need the "
               "whole of dynamics. Spotting when it applies is the skill.",
    "learning_objectives": [
        "Compute angular momentum for particles and rigid bodies",
        "Identify when external torque vanishes so L is conserved",
        "Apply conservation to collisions and to changing moment of inertia",
    ],
    "sections": [
        {
            "heading": "Defining angular momentum",
            "explanation": "For a rigid body spinning about a fixed axis, L = I omega, "
                           "the direct analogue of p = mv. For a single particle it is "
                           "r cross p, which means a particle moving in a straight line "
                           "still has angular momentum about any point not on that "
                           "line. That surprises people, and it is examined because it "
                           "surprises people.",
            "formulas": [
                "L = I\\omega",
                "\\vec{L} = \\vec{r} \\times \\vec{p}",
                "\\tau_{ext} = \\frac{dL}{dt}",
            ],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph TD\n"
                    "  A[\"System\"] --> B{\"External torque?\"}\n"
                    "  B -->|\"zero\"| C[\"L conserved\"]\n"
                    "  B -->|\"non-zero\"| D[\"dL/dt = tau\"]\n"
                    "  C --> E[\"I1 w1 = I2 w2\"]"
                ),
            },
            "definitions": [
                {"term": "Angular momentum",
                 "definition": "L = I omega about an axis, or r x p for a particle "
                               "about a point"},
            ],
            "examples": [
                {"description": "A particle in a straight line",
                 "illustration": "A particle of momentum p passing a point at "
                                 "perpendicular distance d has L = pd about that "
                                 "point, constant throughout the motion"},
            ],
            "instructor_emphasis": [
                "Internal forces can never change the total angular momentum. Only an "
                "external torque can, which is why you must draw the system boundary "
                "before deciding whether L is conserved.",
            ],
            "common_misconceptions": [
                "That a body moving in a straight line has no angular momentum. It has "
                "L = pd about any point off the line.",
            ],
        },
        {
            "heading": "Conservation in practice",
            "explanation": "When a skater pulls her arms in, I falls and omega rises so "
                           "that I omega stays fixed. Her kinetic energy rises, which "
                           "is not a contradiction: she does work pulling her arms "
                           "against the rotation. Energy is not conserved here, and "
                           "assuming it is produces a wrong answer that looks tidy.",
            "formulas": [
                "I_1\\omega_1 = I_2\\omega_2",
                "K = \\tfrac{1}{2}I\\omega^2 = \\frac{L^2}{2I}",
            ],
            "definitions": [
                {"term": "Rotational collision",
                 "definition": "A collision analysed with L conserved about the pivot, "
                               "since impulsive forces there exert no torque"},
            ],
            "examples": [
                {"description": "Why the skater speeds up",
                 "illustration": "Halving I doubles omega; since K = L^2/2I, halving I "
                                 "doubles K — the extra energy comes from the work she "
                                 "does pulling inward"},
            ],
            "instructor_emphasis": [
                "In any collision with a pivot, take moments about the pivot. The "
                "impulsive reaction there has zero lever arm, so it drops out and L is "
                "conserved even though momentum is not.",
            ],
            "common_misconceptions": [
                "That kinetic energy is conserved whenever angular momentum is. They "
                "are independent: L is conserved without external torque, K only "
                "without dissipation or internal work.",
            ],
        },
    ],
    "questions_and_answers": [
        {"question": "A bullet embeds in a pivoted rod. Which quantity is conserved?",
         "answer": "Angular momentum about the pivot, not linear momentum and not "
                   "energy. The pivot exerts a large impulsive force, but it acts at "
                   "zero distance from the axis so its torque is zero."},
        {"question": "If L is conserved and I halves, what happens to kinetic energy?",
         "answer": "It doubles. K = L^2 / 2I, so halving I at constant L doubles K. "
                   "The energy comes from the work done changing the configuration."},
    ],
    "revision_summary": "L = I omega, or r x p for a particle. Conserved when external "
                        "torque is zero — in particular about a pivot during impact. "
                        "K = L^2/2I, so conserving L does not conserve energy.",
}

ROLLING = {
    "title": "Rolling motion",
    "summary": "Rolling is rotation and translation at once, tied together by v = omega "
               "R. The shape of the body decides who wins a race down a slope, and the "
               "mass and radius cancel out entirely.",
    "learning_objectives": [
        "Split rolling kinetic energy into translational and rotational parts",
        "Derive acceleration on an incline for a rolling body",
        "Explain why mass and radius do not affect the outcome of a race",
    ],
    "sections": [
        {
            "heading": "Rolling without slipping",
            "explanation": "When a body rolls without slipping, the contact point is "
                           "instantaneously at rest. This is the fact everything else "
                           "follows from: the condition v = omega R is not an extra "
                           "assumption but a consequence. Friction here does no work, "
                           "because the point it acts on is not moving, which is why "
                           "energy conservation remains available.",
            "formulas": [
                "v_{cm} = \\omega R",
                "K = \\tfrac{1}{2}Mv^2 + \\tfrac{1}{2}I\\omega^2",
                "K = \\tfrac{1}{2}Mv^2\\left(1 + \\frac{I}{MR^2}\\right)",
            ],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph TD\n"
                    "  A[\"Rolling body\"] --> B[\"Translation of centre: Mv^2/2\"]\n"
                    "  A --> C[\"Rotation about centre: I w^2/2\"]\n"
                    "  B --> D[\"Total K\"]\n"
                    "  C --> D\n"
                    "  A --> E[\"Contact point at rest - friction does no work\"]"
                ),
            },
            "definitions": [
                {"term": "Rolling without slipping",
                 "definition": "Motion in which the contact point is instantaneously "
                               "at rest, giving v = omega R"},
                {"term": "Inertia factor",
                 "definition": "k = I/MR^2: 1 for a ring, 1/2 for a disc, 2/5 for a "
                               "sphere"},
            ],
            "examples": [
                {"description": "Energy split for a disc",
                 "illustration": "With I = MR^2/2, rotation carries 1/3 of the kinetic "
                                 "energy and translation 2/3, whatever the speed"},
            ],
            "instructor_emphasis": [
                "Static friction in rolling does no work. Students deduct energy for "
                "it and get every incline problem slightly wrong.",
            ],
            "common_misconceptions": [
                "That rolling needs friction to keep going. It needs friction to "
                "start rolling or to roll up or down a slope; on the flat, a rolling "
                "body needs none.",
            ],
        },
        {
            "heading": "Racing down an incline",
            "explanation": "Apply energy conservation to a body released from rest and "
                           "the mass and radius cancel completely. What remains is the "
                           "inertia factor I/MR^2, so the order of finish is fixed by "
                           "shape alone: sphere, then disc, then ring. A heavy ring "
                           "loses to a light sphere, and that result is counter-"
                           "intuitive enough to be examined every year.",
            "formulas": [
                "a = \\frac{g\\sin\\theta}{1 + \\frac{I}{MR^2}}",
                "v = \\sqrt{\\frac{2gh}{1 + \\frac{I}{MR^2}}}",
            ],
            "diagram": {
                "type": "flowchart",
                "mermaid_code": (
                    "graph LR\n"
                    "  A[\"Released from rest\"] --> B[\"Sphere k=2/5 fastest\"]\n"
                    "  A --> C[\"Disc k=1/2\"]\n"
                    "  A --> D[\"Ring k=1 slowest\"]\n"
                    "  B --> E[\"Mass and radius cancel\"]\n"
                    "  C --> E\n"
                    "  D --> E"
                ),
            },
            "definitions": [
                {"term": "Minimum friction coefficient",
                 "definition": "mu = tan(theta) · k/(1+k): below this the body slips "
                               "instead of rolling"},
            ],
            "examples": [
                {"description": "The race, settled",
                 "illustration": "Sphere a = 5g sin(theta)/7, disc 2g sin(theta)/3, "
                                 "ring g sin(theta)/2 — the sphere always wins"},
            ],
            "instructor_emphasis": [
                "Mass and radius cancel. If your answer to an incline race depends on "
                "either, you have made an algebra error, and you can catch it without "
                "rechecking the whole solution.",
            ],
            "common_misconceptions": [
                "That the heavier body rolls down faster. Mass cancels; only the "
                "distribution of mass, through I/MR^2, matters.",
            ],
        },
    ],
    "questions_and_answers": [
        {"question": "A ring and a sphere roll from the same height. Which arrives "
                     "first, and does mass matter?",
         "answer": "The sphere, because its inertia factor 2/5 is smaller than the "
                   "ring's 1. Mass and radius cancel out of the acceleration entirely, "
                   "so a heavy sphere still beats a light ring."},
        {"question": "Does friction do work on a body rolling without slipping?",
         "answer": "No. The contact point is instantaneously at rest, so the static "
                   "friction force acts through zero displacement and does no work. "
                   "That is why energy conservation can be used."},
    ],
    "revision_summary": "Rolling: v = omega R, K = (1/2)Mv^2(1 + I/MR^2). On an "
                        "incline a = g sin(theta)/(1 + I/MR^2), so sphere beats disc "
                        "beats ring and mass and radius cancel. Static friction does "
                        "no work.",
}

UNIT = [
    ("Rotational motion 1: Moment of inertia", MOMENT_OF_INERTIA),
    ("Rotational motion 2: Torque and angular acceleration", TORQUE),
    ("Rotational motion 3: Angular momentum", ANGULAR_MOMENTUM),
    ("Rotational motion 4: Rolling motion", ROLLING),
]


def main() -> None:
    with Session(engine) as db:
        course = db.scalar(select(Course).where(Course.code == COURSE_CODE))
        if course is None:
            raise SystemExit(
                f"Course {COURSE_CODE} not found. Run scripts/seed_demo.py first."
            )

        # Spread the lectures over the past fortnight, so "what did I miss" and the
        # study planner have a real timeline to work with rather than four lectures
        # all stamped with the same instant.
        start = datetime.now(UTC) - timedelta(days=14)
        created = 0
        for index, (title, content) in enumerate(UNIT):
            when = start + timedelta(days=index * 3)
            lecture = db.scalar(select(Lecture).where(
                Lecture.course_id == course.id, Lecture.title == title))
            if lecture is None:
                lecture = Lecture(
                    course_id=course.id, title=title,
                    source_type=LectureSourceType.TRANSCRIPT,
                    status=LectureStatus.COMPLETED,
                    created_at=when, updated_at=when,
                )
                db.add(lecture)
                db.flush()
                created += 1
            else:
                lecture.created_at = when

            note = db.scalar(select(Note).where(Note.lecture_id == lecture.id))
            if note is None:
                note = Note(lecture_id=lecture.id, title=content["title"],
                            content=content, status=NoteStatus.APPROVED,
                            created_at=when, updated_at=when)
                db.add(note)
            else:
                note.content = content
                note.status = NoteStatus.APPROVED
                note.updated_at = when

        db.commit()
        print(f"Seeded {len(UNIT)} lectures ({created} new) on {course.code}")
        for title, content in UNIT:
            sections = len(content["sections"])
            formulas = sum(len(s.get("formulas") or []) for s in content["sections"])
            print(f"  - {title}: {sections} sections, {formulas} formulas")


if __name__ == "__main__":
    main()

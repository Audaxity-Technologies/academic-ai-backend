"""The words of the sample algorithms course: its syllabus, nine classes, and practice.

Written by hand for demonstrations; no model produced it and no real class was
recorded. `seed_daa_demo` turns it into rows. Kept apart so the teaching can be read
and corrected without wading through database code. `formulas` are typeset as LaTeX, so
words in them need `\\text{}`.
"""

from app.ai.notes.interactive import sanitise


# (unit, [(topic, description, sessions in the plan)])
SYLLABUS = [
    ("Foundations of Algorithm Analysis", [
        ("Asymptotic notation", "Big O, Omega and Theta; comparing growth rates.", 1),
        ("Recurrences and the master theorem",
         "Writing a recurrence and solving it by tree and by theorem.", 1),
        ("Correctness with loop invariants",
         "Initialisation, maintenance and termination.", 1),
    ]),
    ("Divide and Conquer", [
        ("Merge sort", "Splitting, merging and the cost of each level.", 1),
        ("Quicksort", "Partitioning, pivots, and average against worst case.", 1),
        ("Maximum subarray", "The crossing case and the n log n solution.", 1),
    ]),
    ("Greedy Algorithms", [
        ("Activity selection", "Earliest finish time and the exchange argument.", 1),
        ("Fractional knapsack", "Value density, and why 0/1 knapsack differs.", 1),
        ("Huffman coding", "Prefix codes and building the optimal tree.", 1),
    ]),
    ("Dynamic Programming", [
        ("Memoisation and tabulation",
         "Overlapping subproblems and optimal substructure.", 2),
        ("0/1 knapsack", "The table, the recurrence and recovering the items.", 2),
        ("Longest common subsequence", "The two-string table and tracing back.", 2),
    ]),
    ("Graph Algorithms", [
        ("Dijkstra's algorithm", "Shortest paths with non-negative weights.", 2),
        ("Minimum spanning trees", "Kruskal, Prim and the cut property.", 2),
        ("Network flow", "Augmenting paths, and max flow equals min cut.", 2),
    ]),
    ("Hard Problems", [
        ("Backtracking with N-Queens", "Pruning a search tree.", 2),
        ("P, NP and NP-completeness", "Verifying, solving and reducing.", 2),
        ("Approximation algorithms", "Guarantees when the exact answer is too slow.", 1),
    ]),
]


def _definition(term, definition):
    return {"term": term, "definition": definition}


def _example(description, illustration):
    return {"description": description, "illustration": illustration}


def _section(heading, explanation, *, definitions=(), examples=(), formulas=(),
             emphasis=(), misconceptions=(), diagram=None, interactive=None):
    return {
        "heading": heading, "explanation": explanation,
        "definitions": [_definition(*item) for item in definitions],
        "examples": [_example(*item) for item in examples],
        "formulas": list(formulas), "instructor_emphasis": list(emphasis),
        "common_misconceptions": list(misconceptions),
        "diagram": ({"type": "flowchart", "mermaid_code": diagram}
                    if diagram else None),
        # Checked by the same gate a generated figure passes, so the sample
        # cannot show a student something the real pipeline would refuse.
        "interactive": sanitise(interactive) if interactive else None,
    }


def _note(title, summary, objectives, sections, questions, revision):
    return {
        "title": title, "summary": summary, "learning_objectives": objectives,
        "sections": sections,
        "questions_and_answers": [{"question": q, "answer": a} for q, a in questions],
        "revision_summary": revision,
    }


# One per taught topic, in syllabus order. `evidence` is quoted from the transcript.
CLASSES = [
    {
        "topic": "Asymptotic notation",
        "transcript": (
            "Good morning. Before we design any algorithm we need a way to compare two "
            "of them that does not depend on whose laptop is faster. Asymptotic "
            "notation describes how the running time grows as the input grows, and it "
            "ignores constant factors and lower order terms. Take three n squared plus "
            "ten n plus fifty. Once n is large the n squared term decides everything, "
            "so we say it is Theta of n squared. Big O is an upper bound, Omega is a "
            "lower bound, and Theta means both at once. Please do not say big O when "
            "you mean the exact growth. Insertion sort is O of n squared, and it is "
            "also, truthfully, O of n cubed. That second statement is correct and "
            "useless. And remember, big O is not the same thing as worst case. Worst "
            "case picks the input, big O bounds the function."),
        "evidence": "Big O is an upper bound, Omega is a lower bound, and Theta means "
                    "both at once.",
        "note": _note(
            "Asymptotic Notation: Comparing How Algorithms Grow",
            "Running time is compared by how it grows with input size, not in seconds. "
            "Big O bounds growth from above, Omega from below, and Theta from both.",
            ["Classify a running time using O, Omega and Theta",
             "Order common growth rates from slowest to fastest",
             "Separate an asymptotic bound from a worst-case input"],
            [
                _section(
                    "Why constants are dropped",
                    "An algorithm's running time is a function of the input size n. For "
                    "large n the fastest-growing term dominates, so lower-order terms "
                    "and constant factors are dropped. This makes the comparison "
                    "independent of the machine and the programming language.",
                    examples=[("Simplifying 3n² + 10n + 50",
                               "At n = 1000 the terms are 3,000,000, 10,000 and 50. The "
                               "first is over 99% of the total, so the function is "
                               "Θ(n²).")],
                    emphasis=["Compare growth, not seconds."],
                    interactive={
                        "title": "Move n and watch which term decides",
                        "caption": "The instructor's own example: 3n\u00b2 + 10n + 50. "
                                   "Drag the input size and see when the squared term "
                                   "takes over.",
                        "variables": [
                            {"name": "n", "label": "Input size n", "min": 1,
                             "max": 1000, "step": 1, "value": 20},
                        ],
                        "outputs": [
                            {"label": "3n\u00b2", "expression": "3 * n ^ 2"},
                            {"label": "10n", "expression": "10 * n"},
                            {"label": "50", "expression": "50"},
                        ],
                        "plot": {"against": "n"},
                    }),
                _section(
                    "The three bounds",
                    "O gives an upper bound, Ω a lower bound, and Θ a tight bound that "
                    "holds from both sides. A correct upper bound can still be "
                    "uninformative: insertion sort is O(n²) and also O(n³).",
                    definitions=[
                        ("Big O", "f(n) is O(g(n)) if f(n) ≤ c·g(n) for some constant "
                                  "c > 0 and all n ≥ n₀."),
                        ("Big Omega", "f(n) is Ω(g(n)) if f(n) ≥ c·g(n) for some "
                                      "constant c > 0 and all n ≥ n₀."),
                        ("Theta", "f(n) is Θ(g(n)) if it is both O(g(n)) and "
                                  "Ω(g(n))."),
                    ],
                    formulas=[r"1 < \log n < n < n\log n < n^2 < 2^n < n!"],
                    misconceptions=["Big O does not mean worst case. Worst case chooses "
                                    "the input; big O bounds a function."],
                    interactive={
                        "title": "The ordering, as numbers",
                        "caption": "The growth rates the instructor listed, side by "
                                   "side at the same n.",
                        "variables": [
                            {"name": "n", "label": "Input size n", "min": 2,
                             "max": 30, "step": 1, "value": 10},
                        ],
                        "outputs": [
                            {"label": "log\u2082 n", "expression": "log2(n)"},
                            {"label": "n log\u2082 n", "expression": "n * log2(n)"},
                            {"label": "n\u00b2", "expression": "n ^ 2"},
                            {"label": "2\u207f", "expression": "2 ^ n"},
                        ],
                    }),
            ],
            [("Is 5n + 20 in O(n²)?",
              "Yes. It is a true upper bound, though not a tight one. The tight "
              "statement is Θ(n)."),
             ("Which grows faster, n log n or n²?",
              "n². Dividing both by n leaves log n against n.")],
            "Drop constants and lower-order terms. O is an upper bound, Ω a lower bound, "
            "Θ both. State the tight bound when you know it."),
    },
    {
        "topic": "Recurrences and the master theorem",
        "transcript": (
            "Today, recursion. When an algorithm calls itself, its running time calls "
            "itself too, and that is a recurrence. Merge sort does two half-size "
            "problems and then linear work to merge, so T of n is two T of n by two "
            "plus n. Draw the recursion tree. Every level adds up to n, and there are "
            "log n levels, so the total is n log n. The master theorem saves you the "
            "drawing. Compare the work at the root with n to the power log base b of a. "
            "If the leaves dominate, the answer is the leaves. If they tie, multiply by "
            "log n. If the root dominates, the answer is the root. But check the form "
            "first. If the subproblems are not equal in size, the theorem in this form "
            "simply does not apply."),
        "evidence": "Compare the work at the root with n to the power log base b of a.",
        "note": _note(
            "Recurrences and the Master Theorem",
            "The cost of a recursive algorithm is written as a recurrence, then solved "
            "by summing a recursion tree or by applying the master theorem.",
            ["Write the recurrence for a divide-and-conquer algorithm",
             "Solve it with a recursion tree",
             "Choose the correct case of the master theorem"],
            [
                _section(
                    "From code to recurrence",
                    "An algorithm that makes a recursive calls on inputs of size n/b and "
                    "does f(n) other work costs T(n) = a·T(n/b) + f(n). A recursion tree "
                    "adds the work level by level.",
                    examples=[("Merge sort",
                               "T(n) = 2T(n/2) + n. Each of the log₂ n levels costs n, "
                               "so the total is Θ(n log n).")],
                    diagram="flowchart TD\n    A[\"n\"] --> B[\"n/2\"]\n"
                            "    A --> C[\"n/2\"]\n    B --> D[\"n/4\"]\n"
                            "    B --> E[\"n/4\"]\n    C --> F[\"n/4\"]\n"
                            "    C --> G[\"n/4\"]"),
                _section(
                    "The master theorem",
                    "Compare f(n) with n to the power log_b a, which counts the leaves "
                    "of the tree. Whichever grows polynomially faster gives the answer. When they "
                    "match, every level costs the same and a factor of log n appears. "
                    "The third case also needs the regularity condition on f.",
                    formulas=[r"f(n)\text{ smaller: }T(n) = \Theta(n^{\log_b a})",
                              r"f(n)\text{ equal: }T(n) = \Theta(n^{\log_b a}\log n)",
                              r"f(n)\text{ larger: }T(n) = \Theta(f(n))"],
                    examples=[("T(n) = 8T(n/2) + n²",
                               "n^(log₂ 8) = n³ beats n², so T(n) = Θ(n³).")],
                    misconceptions=["The theorem does not apply when subproblems have "
                                    "different sizes, as in T(n) = T(n/3) + T(2n/3) + "
                                    "n."]),
            ],
            [("Solve T(n) = T(n/2) + 1.",
              "a = 1 and b = 2, so n^(log₂ 1) = 1 matches f(n). T(n) = Θ(log n), which "
              "is binary search.")],
            "T(n) = a·T(n/b) + f(n). Compare f(n) with n to the power log_b a: "
            "leaves, tie with an extra log n, or root."),
    },
    {
        "topic": "Correctness with loop invariants",
        "transcript": (
            "So far we asked how fast. Today we ask, is it right? Testing shows an "
            "algorithm works on the inputs you tried. A proof shows it works on all of "
            "them. A loop invariant is a statement that is true before every iteration "
            "of the loop. You prove three things. Initialisation, it is true before the "
            "first iteration. Maintenance, if it is true before one iteration it is "
            "true before the next. And termination, when the loop ends the invariant "
            "tells you the algorithm did its job. This is induction, wearing different "
            "clothes. For insertion sort the invariant is that the part to the left of "
            "the current index is sorted and holds the same elements it started with. "
            "Students forget that second half, and then a program that writes zeros "
            "everywhere counts as sorting."),
        "evidence": "A loop invariant is a statement that is true before every iteration "
                    "of the loop.",
        "note": _note(
            "Proving Correctness with Loop Invariants",
            "A loop invariant is a statement that holds before every iteration. Proving "
            "initialisation, maintenance and termination shows that a loop is correct "
            "for every input.",
            ["State a useful invariant for a loop",
             "Prove initialisation, maintenance and termination",
             "Explain how the method mirrors induction"],
            [
                _section(
                    "The three steps",
                    "Initialisation shows the invariant holds before the first "
                    "iteration. Maintenance shows each iteration preserves it. "
                    "Termination combines the invariant with the reason the loop "
                    "stopped, giving the result we wanted.",
                    definitions=[("Loop invariant",
                                  "A property that is true before each iteration of a "
                                  "loop and, at the end, implies correctness.")],
                    emphasis=["Termination is the step that pays off. Without it you "
                              "have proved something true but not useful."],
                    diagram="flowchart LR\n    A[Initialisation] --> B[Maintenance]\n"
                            "    B --> B\n    B --> C[Termination]\n"
                            "    C --> D[Algorithm is correct]"),
                _section(
                    "Insertion sort",
                    "Before iteration i, the first i elements are sorted and are the "
                    "same elements that were originally there. Each iteration inserts "
                    "the next element in its place. At the end i = n, so the whole "
                    "array is sorted.",
                    examples=[("Sorting 5, 2, 4",
                               "[5] → [2, 5] → [2, 4, 5]. The sorted part grows by one "
                               "each time.")],
                    misconceptions=["\"The prefix is sorted\" is not enough. It must "
                                    "also contain the original elements."]),
            ],
            [("What does maintenance correspond to in induction?",
              "The inductive step: assuming it holds before one iteration, show it "
              "holds before the next.")],
            "State the invariant, then prove initialisation, maintenance and "
            "termination. It is induction applied to a loop."),
    },
    {
        "topic": "Merge sort",
        "transcript": (
            "Unit two, divide and conquer. Split the problem, solve the pieces, combine "
            "the answers. In merge sort the split is trivial and all the real work is "
            "in the merge. Two sorted lists, two fingers, one on each. Compare, take "
            "the smaller, move that finger. Merging two sorted halves takes linear time "
            "because every comparison places one element for good. Two halves plus "
            "linear work gives n log n, and here is the important part, it is n log n "
            "always. Best case, worst case, already sorted, it does not care. The price "
            "is memory. You need an extra array of size n. And keep it stable. When the "
            "two values are equal, take from the left."),
        "evidence": "Merging two sorted halves takes linear time because every "
                    "comparison places one element for good.",
        "note": _note(
            "Merge Sort: Sorting by Splitting and Merging",
            "Merge sort halves the array, sorts each half recursively and merges them in "
            "linear time. It takes Θ(n log n) on every input and needs Θ(n) extra "
            "memory.",
            ["Trace merge sort on a small array",
             "Explain why merging is linear",
             "State its time, space and stability"],
            [
                _section(
                    "Divide, conquer, combine",
                    "Splitting takes constant time. The two halves are sorted "
                    "recursively until they hold one element. Merging does the work: it "
                    "repeatedly moves the smaller front element into the output.",
                    examples=[("Merging [2, 7] and [3, 5]",
                               "2, then 3, then 5, then 7. Three comparisons place four "
                               "elements.")],
                    diagram="flowchart TD\n    A[\"7 2 5 3\"] --> B[\"7 2\"]\n"
                            "    A --> C[\"5 3\"]\n    B --> D[\"2 7\"]\n"
                            "    C --> E[\"3 5\"]\n    D --> F[\"2 3 5 7\"]\n"
                            "    E --> F"),
                _section(
                    "Cost and stability",
                    "T(n) = 2T(n/2) + Θ(n) gives Θ(n log n) in the best, average and "
                    "worst cases. The usual version needs an auxiliary array.",
                    definitions=[("Stable sort",
                                  "A sort that keeps equal elements in their original "
                                  "order.")],
                    formulas=[r"T(n) = 2T(n/2) + \Theta(n) = \Theta(n\log n)"],
                    emphasis=["On a tie, take from the left half. That single rule makes "
                              "merge sort stable."],
                    misconceptions=["An already sorted array does not make standard "
                                    "merge sort linear."]),
            ],
            [("Why might quicksort be chosen over merge sort for an array?",
              "Quicksort sorts in place and is usually faster in practice, at the cost "
              "of a quadratic worst case.")],
            "Split, sort, merge. Θ(n log n) always, Θ(n) extra memory, stable when ties "
            "take from the left."),
    },
    {
        "topic": "Quicksort",
        "transcript": (
            "Quicksort is merge sort turned inside out. Here the combine step is "
            "nothing and all the work is in the split. Pick a pivot, put smaller "
            "elements to its left and larger ones to its right. After partitioning, the "
            "pivot is in its final position and never moves again. If the pivot lands "
            "near the middle each time we get n log n. If it lands at the edge every "
            "time, we get n squared. And the classic way to make that happen is to pick "
            "the first element on an array that is already sorted. That is not a rare "
            "input, that is Tuesday. So choose the pivot at random. No particular input "
            "is bad any more, and the expected time is n log n."),
        "evidence": "After partitioning, the pivot is in its final position and never "
                    "moves again.",
        "note": _note(
            "Quicksort: Partitioning Around a Pivot",
            "Quicksort partitions the array around a pivot and sorts each side. It is "
            "Θ(n log n) on average and Θ(n²) in the worst case; a random pivot removes "
            "any dependably bad input.",
            ["Partition an array around a pivot",
             "Explain what causes the worst case",
             "Justify choosing the pivot at random"],
            [
                _section(
                    "Partitioning",
                    "Partitioning scans the array once, moving elements smaller than the "
                    "pivot to its left and the rest to its right. The pivot is then in "
                    "its final position, so only the two sides remain to be sorted.",
                    examples=[("Partitioning 4, 8, 1, 6, 3 around 4",
                               "One valid result is 3, 1, 4, 6, 8. The 4 will not move "
                               "again.")],
                    diagram="flowchart TD\n    A[Choose a pivot] --> B[Partition]\n"
                            "    B --> C[Sort smaller elements]\n"
                            "    B --> D[Sort larger elements]"),
                _section(
                    "Average and worst case",
                    "Balanced splits give Θ(n log n). If every split leaves one side "
                    "empty, the recurrence is T(n) = T(n−1) + Θ(n), which is Θ(n²). "
                    "Taking the first element as the pivot does this on sorted input.",
                    formulas=[r"\text{Balanced: }T(n) = 2T(n/2) + \Theta(n) = \Theta(n\log n)",
                              r"\text{Worst: }T(n) = T(n-1) + \Theta(n) = \Theta(n^2)"],
                    emphasis=["Sorted input is common in practice, so a first-element "
                              "pivot is a real risk."],
                    misconceptions=["A random pivot does not remove the worst case. It "
                                    "makes it extremely unlikely for any input."]),
            ],
            [("What is the recurrence when the pivot is always the smallest element?",
              "T(n) = T(n−1) + Θ(n), which solves to Θ(n²).")],
            "Partition, then sort each side. Average Θ(n log n), worst Θ(n²). Choose the "
            "pivot at random."),
    },
    {
        "topic": "Maximum subarray",
        "transcript": (
            "Here is a problem with a story. You have the daily change in a share price "
            "and you want the best run of consecutive days. Trying every start and "
            "every end is n squared. Divide and conquer does better. Cut the array in "
            "the middle. The best run is entirely in the left, entirely in the right, "
            "or it crosses the middle, and there is no fourth option. The two sides are "
            "recursion. The crossing case looks hard but it is linear. Start at the "
            "middle, walk left keeping the best sum, then walk right keeping the best "
            "sum, and add them. So it is the merge sort recurrence again, n log n. "
            "There is a linear algorithm too, Kadane's, and we will meet that idea "
            "again in dynamic programming."),
        "evidence": "The best run is entirely in the left, entirely in the right, or it "
                    "crosses the middle, and there is no fourth option.",
        "note": _note(
            "The Maximum Subarray Problem",
            "Finding the consecutive elements with the largest sum shows how to handle "
            "answers that cross the midpoint. Divide and conquer solves it in "
            "Θ(n log n).",
            ["State the three places the best subarray can be",
             "Compute the crossing sum in linear time",
             "Derive the overall running time"],
            [
                _section(
                    "Three cases",
                    "Split the array at its midpoint. The best subarray lies in the left "
                    "half, in the right half, or crosses the middle. The first two are "
                    "solved recursively and the answer is the largest of the three.",
                    diagram="flowchart TD\n    A[Split at the middle] --> B[Best in left]"
                            "\n    A --> C[Best crossing]\n    A --> D[Best in right]\n"
                            "    B --> E[Take the largest]\n    C --> E\n    D --> E"),
                _section(
                    "The crossing sum",
                    "A crossing subarray must include both elements at the middle. Its "
                    "best left part and best right part are independent, so each is found "
                    "by one walk outwards from the middle.",
                    examples=[("Array 3, −5, 4, 6, −2, 1 split after the third element",
                               "Best leftward sum is 4 and best rightward sum is 6, so "
                               "the best crossing sum is 10.")],
                    formulas=[r"T(n) = 2T(n/2) + \Theta(n) = \Theta(n\log n)"],
                    misconceptions=["The answer is not simply the larger of the two "
                                    "halves. Forgetting the crossing case is the usual "
                                    "error."]),
            ],
            [("Why is the crossing case linear?",
              "Each walk from the middle visits every element of one half once.")],
            "Left, right or crossing. The crossing sum is two outward walks, so the "
            "total is Θ(n log n)."),
    },
    {
        "topic": "Activity selection",
        "transcript": (
            "Unit three, greedy algorithms. A greedy algorithm makes the choice that "
            "looks best now and never goes back. Often that is wrong, so the interesting "
            "question is when it is right. One hall, many requests, fit in as many as "
            "you can. Shortest first fails. Earliest start fails. Choose the activity "
            "that finishes earliest, because it leaves the most room for everything "
            "else. Now prove it. Take any optimal schedule and swap its first activity "
            "for ours. Ours finishes no later, so nothing clashes and the count is the "
            "same. That is the exchange argument, and you will use it for every greedy "
            "proof in this unit. After sorting, one pass is enough, so it is n log n."),
        "evidence": "Choose the activity that finishes earliest, because it leaves the "
                    "most room for everything else.",
        "note": _note(
            "Activity Selection and the Exchange Argument",
            "To fit the most non-overlapping activities into one room, repeatedly take "
            "the one that finishes first. An exchange argument proves this greedy choice "
            "is optimal.",
            ["Apply the earliest-finish rule",
             "Show by example why other rules fail",
             "Prove a greedy choice with an exchange argument"],
            [
                _section(
                    "The rule",
                    "Sort the activities by finish time. Take the first, then keep "
                    "taking the next one that starts at or after the last chosen finish.",
                    examples=[("Activities (1–4), (3–5), (0–6), (5–7), (6–10)",
                               "Take 1–4, skip 3–5 and 0–6, take 5–7, skip 6–10. Two "
                               "activities fit, which is the most possible.")],
                    misconceptions=["Choosing the shortest activity first can fail: a "
                                    "short one may overlap two others that would both "
                                    "have fitted."]),
                _section(
                    "Why it is optimal",
                    "Take any optimal schedule and replace its first activity with the "
                    "earliest-finishing one. It finishes no later, so nothing after it "
                    "clashes and the number of activities is unchanged. Repeating this "
                    "turns the optimal schedule into the greedy one.",
                    definitions=[("Exchange argument",
                                  "A proof that swaps part of an optimal solution for "
                                  "the greedy choice without making it worse.")],
                    emphasis=["A greedy algorithm without a proof is only a guess."]),
            ],
            [("What is the running time?",
              "Θ(n log n) to sort by finish time, then one linear pass.")],
            "Earliest finish first. Prove it by exchange. Sorting makes it Θ(n log n)."),
    },
    {
        "topic": "Fractional knapsack",
        "transcript": (
            "A bag that carries fifty kilos, and goods you may cut into pieces, like "
            "grain or gold dust. Take the item with the highest value per kilo first, "
            "and cut the last one to fill the bag exactly. That is the whole algorithm. "
            "Why is it right? If any solution leaves out some of the densest item, swap "
            "in a kilo of it and the value goes up. Exchange argument again. Now be "
            "careful. If the items cannot be cut, greedy fails. Ten kilos for sixty, "
            "twenty for a hundred, thirty for a hundred and twenty. Greedy by density "
            "takes the first two and gets one sixty. The best is the last two, two "
            "twenty. Same story, one word different, and we need dynamic programming."),
        "evidence": "Take the item with the highest value per kilo first, and cut the "
                    "last one to fill the bag exactly.",
        "note": _note(
            "Fractional Knapsack and Where Greedy Stops Working",
            "When items can be divided, filling the knapsack in order of value per unit "
            "weight is optimal. When they cannot, the same rule can fail.",
            ["Solve a fractional knapsack instance",
             "Explain why value density is the right measure",
             "Give a case where greedy fails for 0/1 knapsack"],
            [
                _section(
                    "The greedy solution",
                    "Compute value divided by weight for each item and sort from highest "
                    "to lowest. Take whole items while they fit, then a fraction of the "
                    "next one to fill the remaining capacity.",
                    definitions=[("Value density", "An item's value divided by its "
                                                   "weight.")],
                    examples=[("Capacity 50 kg; items 10 kg for 60, 20 kg for 100, "
                               "30 kg for 120",
                               "Densities are 6, 5 and 4. Take the first two, then "
                               "20 kg of the third: 60 + 100 + 80 = 240.")],
                    formulas=[r"\text{density} = \frac{\text{value}}{\text{weight}}"]),
                _section(
                    "Items that cannot be cut",
                    "With the same three items and no cutting, greedy takes the first "
                    "two for 160 and leaves 20 kg empty. The last two are worth 220.",
                    emphasis=["One changed word, from fractional to 0/1, changes which "
                              "technique works."],
                    misconceptions=["Greedy by density is not optimal for 0/1 "
                                    "knapsack."]),
            ],
            [("How long does fractional knapsack take?",
              "Θ(n log n), because sorting by density dominates the single pass.")],
            "Sort by value per unit weight and fill up, cutting the last item. Optimal "
            "for fractional, not for 0/1."),
    },
    {
        "topic": "Huffman coding",
        "transcript": (
            "Last greedy algorithm, and you use it every day, it is inside zip files. "
            "Common letters should get short codes. But the decoder has to know where "
            "one letter ends, so we want a prefix code. No codeword is the beginning of "
            "another codeword. Think of a binary tree with letters only at the leaves. "
            "Left is zero, right is one. To build the best tree, repeatedly merge the "
            "two least frequent nodes into one. The rare letters sink to the bottom and "
            "get the long codes. With a min-heap each step is log n, so the whole thing "
            "is n log n. And notice, the codes themselves are not unique. If you swap "
            "left and right you get different codes of the same length, and both are "
            "correct."),
        "evidence": "To build the best tree, repeatedly merge the two least frequent "
                    "nodes into one.",
        "note": _note(
            "Huffman Coding: Optimal Prefix Codes",
            "Huffman's algorithm gives frequent symbols short codes by repeatedly "
            "merging the two least frequent nodes. The result is an optimal prefix code.",
            ["Explain why a prefix code can be decoded without separators",
             "Build a Huffman tree from frequencies",
             "Compute the total encoded length"],
            [
                _section(
                    "Prefix codes",
                    "In a prefix code no codeword begins another, so a decoder always "
                    "knows where a symbol ends. Such a code is a binary tree with "
                    "symbols only at its leaves.",
                    definitions=[("Prefix code", "A code in which no codeword is a "
                                                 "prefix of another.")]),
                _section(
                    "Building the tree",
                    "Put every symbol in a min-heap by frequency. Remove the two "
                    "smallest, join them under a new node with their combined frequency, "
                    "and put that back. Repeat until one tree remains.",
                    examples=[("Frequencies a = 5, b = 2, c = 1, d = 1",
                               "Join c and d (2), then that with b (4), then with a (9). "
                               "Code lengths are a 1, b 2, c 3, d 3, so the total is "
                               "5 + 4 + 3 + 3 = 15 bits, against 18 with fixed "
                               "2-bit codes.")],
                    formulas=[r"\text{Total bits} = \sum \text{frequency} "
                              r"\times \text{code length}"],
                    misconceptions=["Huffman codes are not unique. Different trees can "
                                    "give the same optimal total."],
                    diagram="flowchart TD\n    R[\"9\"] -->|0| A[\"a 5\"]\n"
                            "    R -->|1| X[\"4\"]\n    X -->|0| B[\"b 2\"]\n"
                            "    X -->|1| Y[\"2\"]\n    Y -->|0| C[\"c 1\"]\n"
                            "    Y -->|1| D[\"d 1\"]"),
            ],
            [("What is the running time with n symbols?",
              "Θ(n log n): n − 1 merges, each with a constant number of heap "
              "operations.")],
            "Merge the two least frequent nodes until one tree is left. Rare symbols get "
            "long codes, and no code begins another."),
    },
]

# topic: two of (prompt, options, index of the right one, explanation)
QUESTIONS = {
    "Asymptotic notation": [
        ("Which is the tight bound for 4n² + 100n?",
         ["Θ(n)", "Θ(n²)", "Θ(n³)", "Θ(n log n)"], 1,
         "The n² term dominates for large n."),
        ("An algorithm is O(n²). Which must be true?",
         ["It takes exactly n² steps", "Its best case is n²",
          "It grows no faster than a constant times n²", "It is slower than O(n)"], 2,
         "Big O is an upper bound only."),
    ],
    "Recurrences and the master theorem": [
        ("What is T(n) = 4T(n/2) + n?",
         ["Θ(n)", "Θ(n log n)", "Θ(n²)", "Θ(n² log n)"], 2,
         "n^(log₂ 4) = n² grows faster than n, so the leaves dominate."),
        ("Which recurrence does not fit T(n) = aT(n/b) + f(n)?",
         ["2T(n/2) + n", "T(n/3) + T(2n/3) + n", "8T(n/2) + n²", "T(n/2) + 1"], 1,
         "Its two subproblems are different sizes."),
    ],
    "Correctness with loop invariants": [
        ("Which step shows the invariant survives an iteration?",
         ["Initialisation", "Maintenance", "Termination", "Partitioning"], 1,
         "Maintenance is the inductive step."),
        ("Why must insertion sort's invariant mention the original elements?",
         ["To save memory", "To make it stable",
          "Otherwise overwriting them all would count as sorting",
          "To reach n log n"], 2,
         "An array of zeros is sorted but is not a sort of the input."),
    ],
    "Merge sort": [
        ("What is merge sort's time on an already sorted array?",
         ["Θ(n)", "Θ(n log n)", "Θ(n²)", "Θ(log n)"], 1,
         "It splits and merges in the same way whatever the order."),
        ("What keeps merge sort stable?",
         ["A random pivot", "Taking from the left half on a tie",
          "Sorting in place", "Using a heap"], 1,
         "Equal elements then keep their original order."),
    ],
    "Quicksort": [
        ("What is certain about the pivot after partitioning?",
         ["It is the median", "It is in its final position", "It is the smallest",
          "It will move once more"], 1,
         "Everything smaller is on one side and the rest on the other."),
        ("The first element is always the pivot. Which input is worst?",
         ["A random array", "An already sorted array", "An array of two elements",
          "A nearly balanced array"], 1,
         "Every split then leaves one side empty, which gives Θ(n²)."),
    ],
    "Maximum subarray": [
        ("Besides the two halves, where can the best subarray be?",
         ["Nowhere else", "Across the middle", "Outside the array",
          "Only at the ends"], 1,
         "The crossing case covers everything the halves miss."),
        ("How long does the crossing sum take to find?",
         ["Θ(1)", "Θ(log n)", "Θ(n)", "Θ(n²)"], 2,
         "It is one walk outwards on each side."),
    ],
    "Activity selection": [
        ("Which activity does the greedy rule take first?",
         ["The shortest", "The earliest to start", "The earliest to finish",
          "The longest"], 2,
         "It leaves the most time for the others."),
        ("What does an exchange argument do?",
         ["Swaps part of an optimal solution for the greedy choice",
          "Tries every order", "Sorts by value", "Splits the input in two"], 0,
         "If the swap never makes things worse, the greedy choice is safe."),
    ],
    "Fractional knapsack": [
        ("By what should the items be ordered?",
         ["Weight", "Value", "Value divided by weight", "Weight divided by value"], 2,
         "The densest items give the most value for the space."),
        ("Items cannot be cut. What follows?",
         ["Greedy by density may fail", "Greedy still always works",
          "The problem becomes linear", "All items fit"], 0,
         "That is 0/1 knapsack, which needs dynamic programming."),
    ],
    "Huffman coding": [
        ("Which two nodes are merged at each step?",
         ["The most frequent two", "The least frequent two", "Any two", "The oldest two"],
         1, "Rare symbols should end up deepest."),
        ("Which set is a prefix code?",
         ["0, 01, 11", "0, 10, 11", "1, 10, 00", "01, 0, 10"], 1,
         "No codeword there begins another."),
    ],
}

# Right (1) or wrong (0) per student, for the two questions of each topic in the order
# above. Recurrences and the two proof topics are where most of the class struggles.
ANSWERS = {
    "undergrad1": ["11", "11", "11", "11", "11", "11", "11", "11", "11"],
    "undergrad2": ["11", "10", "01", "11", "11", "11", "11", "11", "01"],
    "undergrad3": ["11", "01", "10", "11", "01", "11", "10", "11", "11"],
    "undergrad4": ["10", "00", "10", "11", "10", "01", "00", "11", "10"],
    "undergrad5": ["01", "00", "00", "10", "10", "00", "10", "01", "00"],
}

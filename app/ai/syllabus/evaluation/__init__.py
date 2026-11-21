"""Ground-truth evaluation of the production syllabus alignment engine.

Measures whether alignment predictions are trustworthy: whether taught topics are
recognised, untaught ones are rejected, and every positive verdict is backed by real
transcript evidence. It runs the production pipeline and persists nothing.
"""

"""Model-facing side of the recurrence pilot: public items, prompts and answer parsing.

Nothing here knows gold answers. The oracle side lives in ``knotrail.eval.pilot`` and an
import-linter contract forbids this package from importing it.
"""

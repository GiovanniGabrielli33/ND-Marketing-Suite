"""Upper bounds for free-text input.

Most of these fields end up in an LLM prompt or in Firestore, so an unbounded
string means unbounded cost (tokens) and documents near Firestore's 1 MiB cap.
The limits are generous: well above what the UI lets a person type.
"""
from __future__ import annotations

from typing import Annotated, List

from pydantic import Field

SHORT = 200            # names, labels, styles, phone numbers
DESCRIPTION = 5_000    # descriptions, notes, briefs
PROMPT = 4_000         # instructions typed for the AI (chat, custom prompt)
TEMPLATE = 50_000      # template bodies
DOCUMENT = 200_000     # generated HTML documents (same cap as chapters/assets)
MAX_TAGS = 50          # keywords, variables, tags

ShortStr = Annotated[str, Field(max_length=SHORT)]
TagList = Annotated[List[ShortStr], Field(max_length=MAX_TAGS)]

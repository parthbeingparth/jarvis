"""Answers about the date and time, read from the system clock.

A language model has no clock. Asked the date, it reports roughly whenever its
training data ended — which is why JARVIS insisted it was April 2024. Rather than
trusting any model with this, the question is recognized and answered directly,
which is both correct and instant.
"""

from __future__ import annotations

import re
from datetime import datetime

_ASKS_TIME = re.compile(
    r"\b(?:"
    r"what(?:'s| is)? the time|what time is it|"
    r"(?:do you know |could you tell me )?the time(?:\s+now|\s+please)?|"
    r"current time"
    r")\b",
    re.IGNORECASE,
)

_ASKS_DATE = re.compile(
    r"\b(?:"
    r"what(?:'s| is)? (?:the |today'?s? )?date|what date is it|"
    r"what day is it|what(?:'s| is)? today|"
    r"what year is it|which year|what month is it|"
    r"today'?s? date|"
    # "the time and date" asks for both, and only mentions the date second
    r"time and date|date and time"
    r")\b",
    re.IGNORECASE,
)


def _spoken_time(moment: datetime) -> str:
    """Format for speech: "twenty-three minutes past eleven" is a step too far,
    but a leading zero read aloud as "oh nine hundred" is worse."""
    hour = moment.strftime("%I").lstrip("0") or "12"
    return f"{hour}:{moment.strftime('%M %p').replace('AM', 'a.m.').replace('PM', 'p.m.')}"


def answer_clock_question(message: str, now: datetime | None = None) -> str | None:
    """Return a spoken answer when the user asked the date or time, else None."""
    moment = now or datetime.now()
    asks_time = bool(_ASKS_TIME.search(message))
    asks_date = bool(_ASKS_DATE.search(message))

    if not asks_time and not asks_date:
        return None

    date_phrase = moment.strftime("%A, %d %B %Y").replace(" 0", " ")
    if asks_time and asks_date:
        return f"It is {_spoken_time(moment)} on {date_phrase}."
    if asks_time:
        # "p.m." already ends in a full stop
        return f"It is {_spoken_time(moment)}"
    return f"It is {date_phrase}."

"""Chooses which local model answers a given turn.

Two models stay resident. Measured warm on an M-series Mac with 18GB:

    llama3.2:3b   first word 0.31s, finished 1.11s
    qwen2.5:7b    first word 1.21s, finished 2.87s

Nearly a second of that difference lands in the silence after the user stops
talking, which is where lag is felt most. Conversation does not need the larger
model — the smaller one holds the character perfectly well for "good evening" —
so it handles small talk, and anything with actual substance goes to the 7B.

Routing is deliberately a keyword-and-length heuristic rather than a classifier
model: asking a model which model to use would cost the very latency this is
meant to save.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from jarvis_core.config import load_config
from jarvis_core.persona import build_quick_prompt, build_system_prompt

# Asks that reward deliberation: reasoning, generation, or multi-step work.
_DELIBERATE = re.compile(
    r"\b("
    r"why|explain|elaborate|compare|contrast|difference between|"
    r"analyse|analyze|evaluate|assess|summarise|summarize|"
    r"plan|design|architect|strategy|approach|"
    r"write|draft|compose|code|script|function|debug|refactor|fix|"
    r"step by step|walk me through|how (?:do|does|would|can) (?:i|you|we)|"
    r"pros and cons|trade-?offs?|recommend|suggest|advise|should i|"
    r"calculate|solve|prove|derive|translate"
    r")\b",
    re.IGNORECASE,
)

# Small talk, acknowledgements, and status checks — never worth the big model.
_CONVERSATIONAL = re.compile(
    r"^\s*(?:"
    r"h(?:i|ello|ey)|good (?:morning|afternoon|evening|night)|greetings|"
    r"thanks|thank you|cheers|nice|great|ok(?:ay)?|sure|yes|no|yep|nope|"
    r"how are you|what(?:'s| is) up|are you (?:there|up|awake|online)|"
    r"who are you|what(?:'s| is) your name|goodbye|bye|see you|stop|never mind"
    r")\b",
    re.IGNORECASE,
)

# Spoken small talk is short. Past a dozen words the user is describing
# something, and the extra second of thinking is worth it.
_LONG_TURN_WORDS = 12

# Weather, browsing, and recall need tools — never answer those from small talk.
_TOOL_OR_MEMORY = re.compile(
    r"\b("
    r"open|browse|browsing|visit|navigate|weather|temperature|"
    r"search(?: the)? web|web search|google|look up|near me|in my area|nearby|"
    r"distance between|compare .{0,60}(?:laptop|phone|city|cities|macbook|dell)|"
    r"email|emails|inbox|gmail|calendar|meeting|schedule|appointment|"
    r"github|pull requests?|notifications?|repos?|issues?|"
    r"remember|recall|earlier|last time|what did i|you said|we talked|"
    r"spotify|linkedin|integrate with|self.?develop|"
    r"self.?development(?: status)?|"
    r"improve yourself|develop yourself|build yourself|add (?:a )?capability|"
    r"diagnostics?|run diagnostics|full diagnostics|check systems?|"
    r"check capabilities?|launch|screenshot|screen|desktop|"
    r"play .{0,50}(?:spotify|playlist|song|track|album)|"
    r"(?:pause|resume|skip|next|previous|quit|close|volume|louder|quieter) .{0,30}(?:spotify|music|track|song|playback)|"
    r"(?:what(?:'s| is) playing|now playing|current track)|"
    r"application|what's on my|what is on my|look at (?:my |the )?screen|"
    r"build(?:ing)? .{0,60}(?:app|application|website|project|site)|"
    r"create .{0,40}(?:app|application|website|project|site)|"
    r"make .{0,40}(?:app|application|website|project)|workshop|https?://|"
    # "Find the best laptop shops in Delhi", "look for a cafe near Brighton",
    # "where can I buy X in Y", "top rated Z in W" — all need the browser.
    r"(?:find|show me|list|search for|search)\s+.{0,80}?\b(?:in|near|around|around here|close to|at)\b\s+\w+|"
    r"where (?:can|are|is)\s+.{0,60}\b(?:shop|store|place|restaurant|cafe|bar|hotel|market|clinic|dealer|dealership|buy|purchase|get|find)\b|"
    r"best\s+.{0,60}\b(?:in|near|around)\b\s+\w+|"
    r"top(?:\s+\d+)?\s+.{0,60}\b(?:in|near|around)\b\s+\w+"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Route:
    model: str
    system_prompt: str
    quick: bool
    max_tokens: int


def choose(message: str, user_name: str | None = None) -> Route:
    """Pick the model, system prompt, and length budget for one user turn."""
    config = load_config()

    def deep() -> Route:
        return Route(
            config.model,
            build_system_prompt(user_name),
            quick=False,
            max_tokens=config.max_reply_tokens,
        )

    def quick() -> Route:
        # Spoken aloud, a hundred tokens is already half a minute of talking, and
        # nobody wants half a minute in answer to "good evening".
        return Route(
            config.quick_model,
            build_quick_prompt(user_name),
            quick=True,
            max_tokens=min(70, config.max_reply_tokens),
        )

    if not config.quick_routing:
        return deep()

    text = message.strip()
    if _CONVERSATIONAL.match(text) and not _TOOL_OR_MEMORY.search(text):
        return quick()
    if _TOOL_OR_MEMORY.search(text) or _DELIBERATE.search(text):
        return deep()
    if len(text.split()) > _LONG_TURN_WORDS:
        return deep()
    return quick()

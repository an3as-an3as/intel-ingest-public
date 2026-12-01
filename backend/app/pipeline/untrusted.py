"""Helpers for placing untrusted text (scraped articles, model output derived from them) in prompts.

Article text is attacker-controllable. Prompts wrap it in tags such as <article> or <report>; these
helpers make sure the text itself can never close or forge those tags, or fake a new report line.
"""

import re

_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;"}
_WS = re.compile(r"\s+")


def escape(text: str | None) -> str:
    """Escape &, < and > so untrusted text cannot open or close prompt tags."""
    return "".join(_ESCAPES.get(c, c) for c in (text or ""))


def one_line(text: str | None) -> str:
    """Escape and collapse all whitespace (including newlines) to single spaces.

    For fields that must stay on one line, such as titles, so they cannot start a fake
    header or report entry on a new line.
    """
    return _WS.sub(" ", escape(text)).strip()

"""The two ways a request stops before a pull request, and text cleaning."""
from __future__ import annotations


class Refused(Exception):
    """The request is not carried out. `rule` names what refused it."""

    def __init__(self, rule: str, message: str):
        super().__init__(message)
        self.rule = rule
        self.message = message


class Question(Exception):
    """One clarifying question. Nothing happens until a new request answers it."""

    def __init__(self, rule: str, message: str):
        super().__init__(message)
        self.rule = rule
        self.message = message


def clean(value: object, limit: int = 300) -> str:
    """Text from another program, made safe to print: one line of plain ASCII."""
    text = "".join(c if " " <= c <= "~" else " " for c in str(value)[: limit * 4])
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."

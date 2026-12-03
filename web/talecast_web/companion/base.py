"""The companion interface every backend implements (spec D21).

messages: [{"role": "user" | "assistant", "content": str}, ...]
context:  {"ruleset": str, "draft": dict, "options": rules.options(...),
           "tone": str | None, "personality": str, "backstory": str}
          or, for "Suggest ideas" on the campaign form (S11):
          {"kind": "settings", "ruleset": str, "settings": dict}
"""
from dataclasses import dataclass, field


@dataclass
class Reply:
    text: str
    chips: list = field(default_factory=list)   # [{"field", "value", "reason"}], unfiltered


class CompanionUnavailable(Exception):
    """The companion can't answer right now; .reason says why, in plain words."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Companion:
    def reply(self, messages, context) -> Reply:
        raise NotImplementedError

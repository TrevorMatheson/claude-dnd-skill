"""A companion that answers without Claude: for tests and for trying the page."""
from .base import Companion, CompanionUnavailable, Reply

# What MYDM_COMPANION=fake says when no reply was given. Every chip is valid
# for the 2024 quick build, so the page can be tried end to end.
CANNED = Reply(
    text=("This is the practice companion (MYDM_COMPANION=fake), so this is a canned reply. "
          "A grumpy dwarf baker sounds great! Why did they leave the bakery, "
          "and do they still carry a rolling pin?"),
    chips=[
        {"field": "species", "value": "Dwarf", "reason": "Sturdy, stubborn and good with heat."},
        {"field": "background", "value": "Soldier", "reason": "Maybe the bakery fed an army on the march."},
        {"field": "name", "value": "Thorga Flourbeard", "reason": "A baker's name with a dwarf's beard."},
        {"field": "personality", "value": "Grumbles at everyone, then quietly hands out warm bread.",
         "reason": "Grumpy outside, kind inside."},
        {"field": "backstory",
         "value": ("Thorga baked for a mountain hold until a dragon's raid burned her ovens. "
                   "She marched with the army that drove it off, feeding soldiers on the road, "
                   "and now she wants to see the world before she settles down to bake again."),
         "reason": "Ties the bakery to the Soldier background."},
    ],
)

# What it says to "Suggest ideas" on the campaign settings form (S11). Every
# chip is valid for the settings schema, whatever the rating.
CANNED_SETTINGS = Reply(
    text=("This is the practice helper (MYDM_COMPANION=fake), so these are canned ideas. "
          "A sea-going campaign with islands to explore suits a table that likes to roam, "
          "and lingering injuries make every fight matter."),
    chips=[
        {"field": "setting", "value": "pirates", "reason": "Ships, islands and treasure maps to chase."},
        {"field": "focus", "value": "exploration", "reason": "Every island is a new place to find."},
        {"field": "mechanics", "value": "lingering_injuries",
         "reason": "A scar or a limp makes each fight a story."},
        {"field": "tone", "value": "lighthearted", "reason": "Swashbuckling fun with real stakes now and then."},
    ],
)


class FakeCompanion(Companion):
    def __init__(self, reply=None, unavailable=None):
        self._reply = reply
        self._unavailable = unavailable
        self.calls = []

    def reply(self, messages, context):
        self.calls.append((messages, context))
        if self._unavailable:
            raise CompanionUnavailable(self._unavailable)
        if self._reply is not None:
            return self._reply
        return CANNED_SETTINGS if context.get("kind") == "settings" else CANNED

"""The AI companion beside the creator (plan S8; spec D19-D21).

One swap-out interface (base.Companion). MYDM_COMPANION picks the backend:
"cli" runs `claude -p` on the host's Claude Code sign-in, "fake" is for tests
and for trying the page without Claude. The hosted API backend belongs to the
hosting spec.
"""


def make_backend(name):
    name = (name or "cli").strip().lower()
    if name == "cli":
        from .cli import CliCompanion
        return CliCompanion()
    if name == "fake":
        from .fake import FakeCompanion
        return FakeCompanion()
    raise ValueError(f'MYDM_COMPANION must be "cli" or "fake", not {name!r}')

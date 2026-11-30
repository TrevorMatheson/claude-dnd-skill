"""Two bugs found testing Prod (2026-11-28).

1. NPC voices ignored gender: Grumbold ("his tavern") and Skritch ("refers to
   himself") were given British female voices. An NPC's voice now follows a
   `- **Gender:**` line, else the pronouns in its npcs.md entry, else a title
   in its name. A wrong voice from before is moved to one that fits, unless
   the DM chose it on purpose with `cast.py set` (which writes
   `- **Voice lock:** yes`).
2. A creature hidden with `combat.py hide` (or `place --hidden`) left the map
   but stayed in the TV's initiative bar. The display server now leaves hidden
   map tokens out of the turn order it sends to screens, and `reveal` puts the
   name back where it was.
"""
import importlib.util
import json
import pathlib
import sys
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent
DISPLAY = REPO / "skills" / "dnd" / "display"
SCRIPTS = REPO / "skills" / "dnd" / "scripts"
sys.path.insert(0, str(DISPLAY))
sys.path.insert(0, str(SCRIPTS))

import cast   # noqa: E402
import paths  # noqa: E402

NPCS = """# NPCs — gender test

### Pip Thistlewaite
- **Role:** quartermaster
- **Secret:** she lost the Heartstone on her watch
- **Voice:** bf_isabella

### Grumbold Ironbelly
- **Role:** tavernkeeper
- **Motivation:** keep his tavern safe
- **Voice:** bf_alice

### Personality
- **Brave ↔ Cowardly:** brave

### Skritch
- **Role:** gang boss
- **Voice:**

### Relationships
- **Knows:** Bogwort — his customer; he regrets the deal

### Lady Venn
- **Role:** noble

### Quill
- **Role:** scribe
- **Gender:** female
- **Notes:** he said, he said, he said (quoting a guard)

### Ash
- **Role:** wanderer
"""


def _section(camp, name):
    lines, _, _ = cast._npc_lines(camp)
    return cast._find(cast._npc_sections(lines), name)


class TestVoiceFollowsGender(unittest.TestCase):

    CAMP = "gender-test"

    def setUp(self):
        self.dir = paths.campaigns_dir() / self.CAMP
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "npcs.md").write_text(NPCS, encoding="utf-8")

    def test_gender_is_read_from_the_entry(self):
        got = {n: _section(self.CAMP, n)["sex"] for n in
               ("Pip Thistlewaite", "Grumbold Ironbelly", "Skritch", "Lady Venn", "Quill", "Ash")}
        self.assertEqual(got, {"Pip Thistlewaite": "f", "Grumbold Ironbelly": "m",
                               "Skritch": "m",      # pronouns under its Relationships
                               "Lady Venn": "f",    # title
                               "Quill": "f",        # Gender: line beats pronouns
                               "Ash": ""})

    def test_new_voices_match_gender(self):
        for name, sex in (("Skritch", "m"), ("Lady Venn", "f"), ("Quill", "f")):
            v = cast.npc_voices(self.CAMP, name)["voice"]
            self.assertEqual(cast.voice_sex(v), sex, f"{name} got {v}")

    def test_a_wrong_old_voice_is_moved_and_a_right_one_kept(self):
        self.assertEqual(cast.npc_voices(self.CAMP, "Pip Thistlewaite")["voice"], "bf_isabella")
        v = cast.npc_voices(self.CAMP, "Grumbold Ironbelly")["voice"]
        self.assertEqual(cast.voice_sex(v), "m", v)
        self.assertEqual(_section(self.CAMP, "Grumbold Ironbelly")["voice"], v, "not written back")
        self.assertEqual(cast.npc_voices(self.CAMP, "Grumbold Ironbelly")["voice"], v, "not stable")

    def test_a_dm_choice_of_the_other_gender_is_kept(self):
        cast.set_voice(self.CAMP, "npc", "Grumbold Ironbelly", "af_bella")
        sec = _section(self.CAMP, "Grumbold Ironbelly")
        self.assertTrue(sec["locked"])
        self.assertEqual(cast.npc_voices(self.CAMP, "Grumbold Ironbelly")["voice"], "af_bella")

    def test_unknown_gender_takes_any_free_voice(self):
        v = cast.npc_voices(self.CAMP, "Ash")["voice"]
        self.assertIn(v, cast.kokoro_voices())

    def test_template_placeholder_is_not_a_gender(self):
        (self.dir / "npcs.md").write_text(
            "### Bram\n- **Gender:** <male / female / other>\n- **Notes:** his axe\n", encoding="utf-8")
        self.assertEqual(_section(self.CAMP, "Bram")["sex"], "m")

    def test_pick_with_no_free_voice_of_that_sex_stays_in_that_sex(self):
        men = [v for v in cast.kokoro_voices() if cast.voice_sex(v) == "m"]
        held = [{"voice": v} for v in men]
        with mock.patch.object(cast.tts, "kokoro_blend_supported", return_value=False):
            v = cast._pick(self.CAMP, held, sex="m")
        self.assertEqual(cast.voice_sex(v), "m", v)


def _import_app():
    spec = importlib.util.spec_from_file_location("dnd_display_app_hidden_turns",
                                                  str(DISPLAY / "dnd-display-app.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestHiddenLeftOutOfTurnOrder(unittest.TestCase):

    CAMP = "hidden-turns-test"

    @classmethod
    def setUpClass(cls):
        cls.app = _import_app()
        cls.app._token_ok = lambda: True
        cls.client = cls.app.app.test_client()
        cls.dir = paths.campaigns_dir() / cls.CAMP
        cls.dir.mkdir(parents=True, exist_ok=True)
        cls.camp_file = paths.campaigns_dir() / "active-hidden-test.txt"
        cls.camp_file.write_text(cls.CAMP, encoding="utf-8")

    def setUp(self):
        self.patch = mock.patch.object(self.app, "CAMP_FILE", str(self.camp_file))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.app._current_stats.clear()
        # Listen as a connected screen does.
        import queue
        self.q = queue.Queue()
        with self.app._clients_lock:
            self.app._clients.append(self.q)
        self.addCleanup(self._drop_client)
        self.sent = []
        self._write_map(hidden=True)

    def _write_map(self, hidden):
        import battlemap as bm
        m = bm.new_map(6, 4)
        bm.place(m, "Havoc", 0, 0, kind="pc")
        bm.place(m, "Goblin 1", 4, 2, kind="npc", hidden=hidden)
        bm.place(m, "Goblin 2", 5, 3, kind="npc")
        bm.save(self.dir, m)

    def _drop_client(self):
        with self.app._clients_lock:
            if self.q in self.app._clients:
                self.app._clients.remove(self.q)

    def _drain(self):
        while not self.q.empty():
            self.sent.append(self.q.get_nowait())

    def _last_order(self):
        self._drain()
        for p in reversed(self.sent):
            if isinstance(p.get("stats"), dict) and "turn_order" in p["stats"]:
                return p["stats"]["turn_order"]
        self.fail("no stats broadcast")

    def test_hidden_creature_left_out_and_put_back_on_reveal(self):
        order = ["Havoc", "Goblin 1", "Goblin 2"]
        r = self.client.post("/stats", json={"turn_order": {"order": order, "current": "Havoc", "round": 1}})
        self.assertLess(r.status_code, 300)
        self.assertEqual(self._last_order()["order"], ["Havoc", "Goblin 2"])
        # The server keeps the whole order.
        self.assertEqual(self.app._current_stats["turn_order"]["order"], order)
        self._write_map(hidden=False)
        self.client.post("/stats", json={"map": None})
        self.assertEqual(self._last_order()["order"], order)

    def test_hidden_creatures_turn_is_not_named(self):
        self.client.post("/stats", json={"turn_order": {"order": ["Havoc", "Goblin 1"],
                                                         "current": "Goblin 1", "round": 1}})
        to = self._last_order()
        self.assertEqual(to["order"], ["Havoc"])
        self.assertEqual(to["current"], "")
        self._drain()
        self.assertNotIn("Goblin 1", json.dumps(self.sent))

    def test_a_screen_that_connects_sees_the_filtered_order(self):
        self.app._current_stats["turn_order"] = {"order": ["Havoc", "Goblin 1"], "current": "Havoc"}
        got = self.app._screen_stats(dict(self.app._current_stats))
        self.assertEqual(got["turn_order"]["order"], ["Havoc"])

    def test_no_map_changes_nothing(self):
        stats = {"turn_order": {"order": ["A", "B"], "current": "A"}}
        with mock.patch.object(self.app, "CAMP_FILE", str(self.dir / "missing.txt")):
            self.assertIs(self.app._screen_stats(stats), stats)


if __name__ == "__main__":
    unittest.main()

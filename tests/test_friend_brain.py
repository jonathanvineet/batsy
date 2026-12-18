"""Friends' own Batsy: their brain, the <remember>/<forget> tags, and the sandbox their chats run in.
Run:  python3 -m unittest tests.test_friend_brain -v      (no Claude, no network)"""
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="batsy-friend-test-")
os.environ["XDG_DATA_HOME"] = _TMP

import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

from batsy import claude_code, web  # noqa: E402


class Cfg(dict):
    def get(self, k, d=None):
        return {"user.name": "Jonathan", "web.friend_daily": 60}.get(k, d)


class App:
    cfg = Cfg()


REHAAN = web.Person("rehaanrafael.john@gmail.com", "Rehaan", False)
OWNER = web.Person("me@example.com", "Jonathan", True)


class FriendBrain(unittest.TestCase):
    def setUp(self):
        f = web._brain_file(REHAAN)
        if f.exists():
            f.unlink()

    def test_set_and_read(self):
        web.set_brain(REHAAN, "Short answers.", "Studies mech\n- Plays football\nstudies MECH\n\n")
        b = web.brain(REHAAN)
        self.assertEqual(b["instructions"], "Short answers.")
        self.assertEqual(b["memories"], ["Studies mech", "Plays football"])  # bullets off, duplicates out

    def test_owner_has_no_friend_brain(self):
        self.assertIn("error", web.set_brain(OWNER, "x"))
        self.assertFalse(web.remember(OWNER, "secret"))

    def test_brains_are_separate(self):
        karan = web.Person("k@example.com", "Karan", False)
        web.remember(REHAAN, "likes biryani")
        self.assertEqual(web.brain(karan)["memories"], [])

    def test_local_commands(self):
        app = App()
        self.assertIn("remember", web._local(app, REHAAN, "remember that I'm vegetarian"))
        self.assertEqual(web.brain(REHAAN)["memories"], ["I'm vegetarian"])
        self.assertIn("vegetarian", web._local(app, REHAAN, "what do you remember about me?"))
        self.assertIn("Forgot 1", web._local(app, REHAAN, "forget vegetarian"))
        self.assertIsNone(web._local(app, OWNER, "remember that the server is down"))  # yours: the real Batsy

    def test_tags_saved_and_stripped(self):
        web.remember(REHAAN, "Uses Windows 10")
        out = web._brain_tags(REHAAN, "Sure, noted.\n<remember>Rehaan is learning Rust</remember>\n"
                                      "<forget>windows 10</forget>")
        self.assertNotIn("<remember>", out)
        self.assertIn("Remembered: Rehaan is learning Rust", out)
        self.assertEqual(web.brain(REHAAN)["memories"], ["Rehaan is learning Rust"])


class Sandbox(unittest.TestCase):
    def test_chat_args_and_brain_in_prompt(self):
        web._SANDBOX[:] = [["--safe-mode", "--restricted"]]
        web.set_brain(REHAAN, "Call me Rae.", ["Plays football"])
        seen = {}

        def fake_run(prompt, label, cwd=None, timeout=0, args=None, **_kw):
            seen.update(prompt=prompt, args=args, cwd=Path(cwd), files=sorted(p.name for p in Path(cwd).iterdir()))
            return "It's a cat.<remember>Rehaan has a cat</remember>"

        with mock.patch.object(claude_code, "run", fake_run):
            r = web.chat(App(), REHAAN, "what's this?", (b"\xff\xd8\xff fake", ".jpg"), "screen")
        a = seen["args"]
        self.assertIn("--safe-mode", a)
        self.assertIn("--restricted", a)
        self.assertIn("--strict-mcp-config", a)
        self.assertEqual(a[a.index("--tools") + 1], "WebSearch,WebFetch,Read")
        self.assertEqual(a[a.index("--allowedTools") + 1], "WebSearch,WebFetch,Read(./picture.jpg)")
        self.assertIn("picture.jpg", seen["files"])
        self.assertIn("Call me Rae.", seen["prompt"])
        self.assertIn("- Plays football", seen["prompt"])
        self.assertFalse(seen["cwd"].exists())  # the folder (and the picture) are gone afterwards
        self.assertTrue(r["say"].startswith("It's a cat."))
        self.assertIn("Rehaan has a cat", web.brain(REHAAN)["memories"])


if __name__ == "__main__":
    unittest.main()

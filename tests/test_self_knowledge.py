import unittest

from eva.memory.self_knowledge import SELF_KNOWLEDGE, with_self_knowledge


class SelfKnowledgeTests(unittest.TestCase):
    def test_added_once(self):
        once = with_self_knowledge("You are EVA.")
        self.assertTrue(once.startswith("You are EVA."))
        self.assertIn(SELF_KNOWLEDGE, once)
        self.assertEqual(with_self_knowledge(once), once)
        self.assertEqual(with_self_knowledge(""), SELF_KNOWLEDGE)
        self.assertEqual(with_self_knowledge(None), SELF_KNOWLEDGE)

    def test_says_the_truth_and_gives_the_commands(self):
        for text in ("remember that", "what do you remember?", "what have you learned about me?",
                     "forget that", "stop learning", "Never say that you store nothing"):
            self.assertIn(text, SELF_KNOWLEDGE)
        self.assertIn("never learn search words or file names", " ".join(SELF_KNOWLEDGE.split()))


if __name__ == "__main__":
    unittest.main()

"""Stage 12b tests. No internet, no LLM, no microphone.

Run from the EVA folder:   python -m unittest tests.test_stage12b_personality -v
"""
import unittest

from eva.personality import (
    ContextBuilder, Language, LanguageTracker, PersonalityEngine, PersonalitySettings,
    RequestKind, StyleProfile, build_persona_block, classify_request, detect_language,
    norm_mode, reply_expects_answer, shape_reply,
)


class LanguageTests(unittest.TestCase):
    def test_english(self):
        self.assertEqual(detect_language("what is the weather today"), Language.ENGLISH)

    def test_hindi_devanagari(self):
        self.assertEqual(detect_language("मुझे नोटपैड खोलना है"), Language.HINDI)

    def test_hinglish_roman(self):
        self.assertEqual(detect_language("mujhe chrome kholo yaar"), Language.HINGLISH)
        self.assertEqual(detect_language("kya time hua"), Language.HINGLISH)

    def test_mixed_scripts_is_hinglish(self):
        self.assertEqual(detect_language("मुझे chrome खोलना है please open it now"), Language.HINGLISH)

    def test_no_letters(self):
        self.assertIsNone(detect_language("1234 !!!"))
        self.assertIsNone(detect_language(""))

    def test_english_with_one_hindi_word_stays_english(self):
        self.assertEqual(detect_language("please open the file for my friend bhai"), Language.ENGLISH)

    def test_tracker_follows_last_meaningful_message(self):
        t = LanguageTracker()
        self.assertEqual(t.observe("mujhe batao kya hua"), Language.HINGLISH)
        self.assertEqual(t.observe("ok"), Language.HINGLISH)        # one short word does not flip
        self.assertEqual(t.observe("1234"), Language.HINGLISH)      # no letters, ignored
        self.assertEqual(t.observe("what is the time now"), Language.ENGLISH)
        self.assertEqual(t.observe("मुझे बताओ"), Language.HINDI)


class RequestKindTests(unittest.TestCase):
    def test_kinds(self):
        cases = {
            "hi": RequestKind.SMALLTALK,
            "thank you": RequestKind.SMALLTALK,
            "how are you": RequestKind.SMALLTALK,
            "open chrome": RequestKind.ACTION,
            "chrome kholo": RequestKind.CHAT,
            "kholo chrome": RequestKind.ACTION,
            "what is a graph neural network": RequestKind.QUESTION,
            "why is the sky blue?": RequestKind.QUESTION,
            "what do you know about me": RequestKind.PERSONAL,
            "mera naam kya hai": RequestKind.PERSONAL,
            "i feel like building something": RequestKind.CHAT,
            "": RequestKind.CHAT,
        }
        for text, expected in cases.items():
            self.assertEqual(classify_request(text), expected, text)


class SettingsTests(unittest.TestCase):
    def test_norm_mode(self):
        class M:  # looks like an enum
            value = "CONVERSATION_MODE"
        self.assertEqual(norm_mode(M()), "conversation")
        self.assertEqual(norm_mode("command"), "command")
        self.assertEqual(norm_mode(None), "command")

    def test_command_is_shorter_than_conversation(self):
        s = PersonalitySettings()
        for kind in ("action", "smalltalk", "question", "personal", "chat"):
            c, v = s.style_for("command", kind), s.style_for("conversation", kind)
            self.assertLessEqual(c.max_sentences, v.max_sentences, kind)
            self.assertLessEqual(s.budget_for("command", kind).session_turns,
                                 s.budget_for("conversation", kind).session_turns, kind)

    def test_unknown_key_falls_back(self):
        s = PersonalitySettings()
        self.assertEqual(s.style_for("weird", "weird"), s.style_for("command", "chat"))


def fake_session(n_total=30):
    def provider(limit):
        turns = []
        for i in range(n_total):
            turns.append(("user", f"user message {i}"))
            turns.append(("eva", f"eva reply {i}"))
        return turns
    return provider


class ContextTests(unittest.TestCase):
    def test_command_action_gets_tiny_context(self):
        b = ContextBuilder(session_turns=fake_session(), recall=lambda q, n: ["likes tea"],
                           habits=lambda n: ["opens chrome"])
        bundle = b.build("open chrome", "command", "action")
        self.assertEqual(len(bundle.session), 1)
        self.assertEqual(bundle.memories, [])
        self.assertEqual(bundle.habits, [])

    def test_smalltalk_in_command_mode_gets_nothing(self):
        b = ContextBuilder(session_turns=fake_session(), recall=lambda q, n: ["x"])
        self.assertTrue(b.build("hi", "command", "smalltalk").is_empty())

    def test_conversation_gets_more(self):
        b = ContextBuilder(session_turns=fake_session(), recall=lambda q, n: ["a", "b", "c", "d", "e"],
                           habits=lambda n: ["h1", "h2", "h3"])
        bundle = b.build("tell me something", "conversation", "chat")
        self.assertGreater(len(bundle.session), 3)
        self.assertEqual(len(bundle.memories), 3)
        self.assertEqual(len(bundle.habits), 2)

    def test_personal_question_gets_most_memories(self):
        b = ContextBuilder(recall=lambda q, n: [f"fact {i}" for i in range(20)])
        self.assertEqual(len(b.build("what do you know about me", "command", "personal").memories), 5)

    def test_current_message_not_repeated(self):
        b = ContextBuilder(session_turns=lambda n: [("eva", "hello"), ("user", "how are you doing today")])
        bundle = b.build("how are you doing today", "conversation", "chat")
        self.assertEqual(bundle.session, [("EVA", "hello")])

    def test_budget_drops_habits_then_memories_then_oldest_turns(self):
        s = PersonalitySettings()
        b = ContextBuilder(s, session_turns=fake_session(), recall=lambda q, n: ["m" * 200] * n,
                           habits=lambda n: ["h" * 200] * n)
        bundle = b.build("tell me something", "conversation", "chat")
        self.assertLessEqual(len(bundle.as_text()), s.budget_for("conversation", "chat").max_chars)
        # the newest chat turn survives trimming
        self.assertEqual(bundle.session[-1], ("EVA", "eva reply 29"))

    def test_long_items_are_clipped(self):
        b = ContextBuilder(recall=lambda q, n: ["x" * 1000])
        bundle = b.build("what is this?", "command", "question")
        self.assertLessEqual(len(bundle.memories[0]), PersonalitySettings().item_max_chars)

    def test_provider_failure_is_skipped_not_fatal(self):
        def boom(*a):
            raise RuntimeError("db locked")
        b = ContextBuilder(session_turns=boom, recall=lambda q, n: ["likes tea"], habits=boom)
        bundle = b.build("tell me about tea", "conversation", "chat")
        self.assertEqual(bundle.memories, ["likes tea"])
        self.assertEqual(len(bundle.warnings), 2)

    def test_no_providers_is_fine(self):
        self.assertTrue(ContextBuilder().build("hello there my friend", "conversation", "chat").is_empty())

    def test_accepts_dict_turns(self):
        b = ContextBuilder(session_turns=lambda n: [{"role": "user", "content": "hi there"},
                                                     {"role": "assistant", "content": "hello"}])
        bundle = b.build("next question", "conversation", "chat")
        self.assertEqual(bundle.session, [("User", "hi there"), ("EVA", "hello")])

    def test_as_text_sections(self):
        b = ContextBuilder(session_turns=lambda n: [("user", "hi")], recall=lambda q, n: ["likes tea"],
                           habits=lambda n: ["opens chrome"])
        text = b.build("tell me a story please", "conversation", "chat").as_text()
        self.assertIn("Recent conversation:", text)
        self.assertIn("Known about the user:", text)
        self.assertIn("Habits", text)


class PersonaBlockTests(unittest.TestCase):
    s = PersonalitySettings()

    def block(self, mode, lang, kind="chat"):
        return build_persona_block(self.s, mode, lang, self.s.style_for(mode, kind))

    def test_command_mode_is_short_and_has_no_smalltalk(self):
        b = self.block("command", Language.ENGLISH, "action")
        self.assertIn("COMMAND", b)
        self.assertIn("at most 1 short sentence ", b)
        self.assertNotIn("follow-up question when it helps", b)

    def test_conversation_mode_allows_a_question(self):
        b = self.block("conversation", Language.ENGLISH)
        self.assertIn("CONVERSATION", b)
        self.assertIn("ONE short, natural question", b)

    def test_language_lines(self):
        self.assertIn("English", self.block("command", Language.ENGLISH))
        self.assertIn("Devanagari", self.block("command", Language.HINDI))
        self.assertIn("Roman", self.block("command", Language.HINGLISH))

    def test_hinglish_devanagari_setting(self):
        s = PersonalitySettings(hinglish_script="devanagari")
        b = build_persona_block(s, "command", Language.HINGLISH, s.style_for("command", "chat"))
        self.assertIn("Devanagari", b)

    def test_gender_setting(self):
        self.assertIn("feminine", self.block("command", Language.HINDI))
        s = PersonalitySettings(self_gender="neutral")
        b = build_persona_block(s, "command", Language.HINDI, s.style_for("command", "chat"))
        self.assertNotIn("feminine", b)
        self.assertNotIn("masculine", b)

    def test_does_not_override_output_format(self):
        b = self.block("command", Language.ENGLISH).lower()
        self.assertIn("do not change the output format", b)


class ShaperTests(unittest.TestCase):
    cmd = StyleProfile(1, 18, False)
    conv = StyleProfile(3, 60, True)

    def test_short_reply_unchanged(self):
        r = shape_reply("Opening Chrome now.", self.cmd)
        self.assertEqual((r.spoken, r.remaining), ("Opening Chrome now.", ""))

    def test_command_keeps_first_sentence_only(self):
        r = shape_reply("It is 5 pm. The sun sets at 6. Take a jacket.", self.cmd)
        self.assertEqual(r.spoken, "It is 5 pm.")
        self.assertEqual(r.remaining, "The sun sets at 6. Take a jacket.")
        self.assertEqual(r.display, "It is 5 pm. The sun sets at 6. Take a jacket.")

    def test_conversation_keeps_three(self):
        r = shape_reply("One. Two. Three. Four. Five.", self.conv)
        self.assertEqual(r.spoken, "One. Two. Three.")
        self.assertEqual(r.remaining, "Four. Five.")

    def test_word_limit(self):
        s = StyleProfile(5, 10, False)
        r = shape_reply("This is a medium sentence here. This second sentence pushes it over the limit.", s)
        self.assertEqual(r.spoken, "This is a medium sentence here.")

    def test_long_single_sentence_is_never_cut_in_the_middle(self):
        text = " ".join(["word"] * 80) + "."
        r = shape_reply(text, self.cmd)
        self.assertEqual(r.spoken, text)
        self.assertEqual(r.remaining, "")

    def test_decimals_do_not_split(self):
        r = shape_reply("The value is 3.5 percent. It is small.", self.cmd)
        self.assertEqual(r.spoken, "The value is 3.5 percent.")

    def test_hindi_danda(self):
        r = shape_reply("मैं नोटपैड खोल रही हूँ। यह थोड़ा समय लेगा। रुकिए।", self.cmd)
        self.assertEqual(r.spoken, "मैं नोटपैड खोल रही हूँ।")
        self.assertTrue(r.remaining.startswith("यह"))

    def test_newlines_and_empty(self):
        self.assertEqual(shape_reply("Line one.\nLine two.", self.cmd).spoken, "Line one.")
        r = shape_reply("   ", self.cmd)
        self.assertEqual((r.spoken, r.remaining, r.display), ("", "", ""))

    def test_expects_answer(self):
        self.assertTrue(reply_expects_answer("Which file do you mean?"))
        self.assertFalse(reply_expects_answer("Done."))
        self.assertFalse(reply_expects_answer(""))


class EngineTests(unittest.TestCase):
    def make(self):
        return PersonalityEngine(
            session_turns=fake_session(),
            recall=lambda q, n: ["likes tea", "studies AI"],
            habits=lambda n: ["opens chrome daily"],
        )

    def test_command_action_plan(self):
        plan = self.make().prepare("open notepad", "command")
        self.assertEqual((plan.mode, plan.kind, plan.language), ("command", RequestKind.ACTION, Language.ENGLISH))
        self.assertEqual(plan.style.max_sentences, 1)
        self.assertNotIn("Known about the user", plan.context_text)
        self.assertIn("COMMAND", plan.persona_block)

    def test_conversation_chat_plan(self):
        plan = self.make().prepare("I feel like learning something new today", "conversation")
        self.assertEqual(plan.mode, "conversation")
        self.assertIn("Recent conversation:", plan.context_text)
        self.assertIn("Known about the user:", plan.context_text)
        self.assertIn("CONVERSATION", plan.persona_block)

    def test_language_switch_reaches_the_prompt(self):
        e = self.make()
        self.assertIn("English", e.prepare("what is the time now", "command").persona_block)
        p = e.prepare("mujhe batao kya chal raha hai", "conversation")
        self.assertEqual(p.language, Language.HINGLISH)
        self.assertIn("Roman", p.persona_block)

    def test_shape_reply_uses_the_plan_style(self):
        e = self.make()
        plan = e.prepare("open notepad", "command")
        r = e.shape_reply("Opening Notepad. It will take a second.", plan)
        self.assertEqual(r.spoken, "Opening Notepad.")

    def test_works_with_no_providers(self):
        plan = PersonalityEngine().prepare("hello there friend", "conversation")
        self.assertEqual(plan.context_text, "")
        self.assertTrue(plan.persona_block)

    def test_broken_provider_shows_up_as_warning(self):
        def boom(*a):
            raise RuntimeError("x")
        plan = PersonalityEngine(recall=boom).prepare("what do you know about me", "command")
        self.assertEqual(len(plan.warnings), 1)

    def test_accepts_modes_enum_from_12a(self):
        from eva.modes import Mode
        self.assertEqual(self.make().prepare("hello there friend", Mode.CONVERSATION).mode, "conversation")


if __name__ == "__main__":
    unittest.main()

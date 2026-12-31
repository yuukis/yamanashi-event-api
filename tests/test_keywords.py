import re
import sys
import time
import unittest
from unittest.mock import patch
from app.keywords import KeywordExtractor, fold, required_literal
from app.keywords import strip_tags
from app.models import Event, Group


def make_event(title="", catch=None, hash_tag=None, description=None,
               group_key=None, group_name=None, keywords=None):
    return Event(
        uid="event_1@example.com",
        event_id=1, title=title, catch=catch, hash_tag=hash_tag,
        event_url="https://example.com/event/1",
        image_url=None,
        started_at="2026-07-01T19:00:00+09:00",
        ended_at="2026-07-01T21:00:00+09:00",
        updated_at="2026-07-01T00:00:00+09:00",
        open_status="preopen", group_key=group_key, group_name=group_name,
        description=description, keywords=keywords
    )


class TestKeywordExtractor(unittest.TestCase):
    def setUp(self):
        self.extractor = KeywordExtractor()

    def test_extract_from_title(self):
        event = make_event(title="Python もくもく会 #10")
        keywords = self.extractor.extract(event)

        self.assertIn("Python", keywords)
        self.assertIn("もくもく会", keywords)

    def test_extract_normalizes_notation(self):
        # variant notations are normalized to the canonical keyword
        event = make_event(title="パイソン入門 ワードプレスではじめるWeb制作")
        keywords = self.extractor.extract(event)

        self.assertIn("Python", keywords)
        self.assertIn("WordPress", keywords)
        self.assertIn("初心者歓迎", keywords)

    def test_coderdojo_spellings_keep_education_tags(self):
        for title in ("CoderDojo", "コーダー道場甲府"):
            with self.subTest(title=title):
                keywords = self.extractor.extract(make_event(title=title))
                self.assertIn("CoderDojo", keywords)
                self.assertIn("子ども向け", keywords)
                self.assertIn("プログラミング教育", keywords)

    def test_aliases_are_literal_and_do_not_add_duplicate_scores(self):
        with patch("app.keywords.yaml.safe_load", return_value={"keywords": [
            {"keyword": "CPP", "aliases": ["C++", "シープラスプラス"],
             "patterns": ["cpp", r"C\+\+"]},
            {"keyword": "Basic", "patterns": ["basic"]},
        ]}):
            extractor = KeywordExtractor()
        self.assertEqual(extractor.extract(make_event(title="C")), [])
        self.assertEqual(extractor.extract(make_event(title="シープラスプラス")), ["CPP"])
        self.assertEqual(extractor.extract(make_event(title="C++ Basic")),
                         ["Basic", "CPP"])

    def test_extract_is_case_insensitive(self):
        event = make_event(title="WORDPRESS meetup")
        keywords = self.extractor.extract(event)

        self.assertIn("WordPress", keywords)

    def test_extract_from_description(self):
        event = make_event(title="第10回 勉強会",
                           description="<p>AWSのハンズオンを行います。</p>")
        keywords = self.extractor.extract(event)

        self.assertIn("AWS", keywords)
        self.assertIn("ハンズオン", keywords)

    def test_extract_returns_at_most_five_keywords(self):
        event = make_event(
            title="Python JavaScript Ruby PHP Java Go入門もくもく会")
        keywords = self.extractor.extract(event)

        self.assertEqual(len(keywords), 5)

    def test_extract_prefers_title_over_description(self):
        event = make_event(
            title="Python Ruby PHP Java JavaScript入門もくもく会",
            description="Dockerも使います。")
        keywords = self.extractor.extract(event)

        self.assertNotIn("Docker", keywords)

    def test_extract_from_group_name(self):
        event = make_event(title="第10回 勉強会", group_name="shingen.py")
        keywords = self.extractor.extract(event)

        self.assertIn("Python", keywords)

    def test_extract_from_group_key(self):
        event = make_event(title="第10回 勉強会", group_key="coderdojokofu")
        keywords = self.extractor.extract(event)

        self.assertIn("子ども向け", keywords)
        self.assertIn("プログラミング教育", keywords)

    def test_extract_returns_empty_list_when_no_match(self):
        event = make_event(title="第10回 定例会")
        keywords = self.extractor.extract(event)

        self.assertEqual(keywords, [])

    def test_extract_does_not_match_partial_english_words(self):
        # "air" must not match the short keyword pattern for "AI"
        event = make_event(title="On the air")
        keywords = self.extractor.extract(event)

        self.assertNotIn("AI", keywords)

    def test_extract_matches_short_words_next_to_japanese(self):
        event = make_event(title="生成AIを学ぼう")
        keywords = self.extractor.extract(event)

        self.assertIn("AI", keywords)

    def test_extract_normalizes_generative_ai_to_ai(self):
        event = make_event(title="ChatGPT活用セミナー")
        keywords = self.extractor.extract(event)

        self.assertIn("AI", keywords)
        self.assertNotIn("生成AI", keywords)


    def test_extract_from_group_uses_its_own_texts(self):
        for field, value in [("title", "Python Club"),
                             ("sub_title", "Pythonの勉強会"),
                             ("description", "<p>Pythonを学ぶ</p>"),
                             ("key", "python-club")]:
            group = Group.from_json({"key": "k", "title": "t", field: value})
            with self.subTest(field=field):
                self.assertIn("Python",
                              self.extractor.extract_from_group(group))

    def test_extract_from_group_accepts_non_string_texts(self):
        for field in ("key", "title", "sub_title", "description"):
            group = Group.from_json(
                {"key": "python", "title": "Python", field: 2026})
            with self.subTest(field=field):
                self.assertEqual(self.extractor.extract_from_group(group),
                                 ["Python"])

    def test_extract_from_group_returns_empty_list_when_no_match(self):
        group = Group.from_json({"key": "k", "title": "t"})
        self.assertEqual(self.extractor.extract_from_group(group), [])

    def test_extract_reuses_the_result_for_unchanged_text(self):
        event = make_event(title="Python もくもく会")
        with patch.object(self.extractor, "_extract",
                          wraps=self.extractor._extract) as extract:
            first = self.extractor.extract(event)
            first.append("changed by the caller")
            second = self.extractor.extract(event)
            event.description = "AWS"
            third = self.extractor.extract(event)

        self.assertEqual(second, ["Python", "もくもく会"])
        self.assertIn("AWS", third)
        self.assertEqual(extract.call_count, 2)

    def test_memo_is_bounded(self):
        with patch("app.keywords.MEMO_MAX_ENTRIES", 3):
            for i in range(10):
                self.extractor.extract(make_event(title=f"Python #{i}"))

        self.assertLessEqual(len(self.extractor._memo), 3)


class TestStripTags(unittest.TestCase):
    def test_strip_tags(self):
        for html, expected in {
            "": "",
            "no tags": "no tags",
            "<p>AWS</p>": " AWS ",
            "<p>1 < 2": " 1 < 2",
            "a > b <i": "a > b <i",
            "<>": "<>",
            # broken markup counts as one tag up to the next ">"
            '<a href="index.html<br>Python': " Python",
        }.items():
            with self.subTest(html=html):
                self.assertEqual(strip_tags(html), expected)

    def test_unclosed_tags_take_linear_time(self):
        # Milliseconds; about 10 s if the time grows quadratically.
        html = "<p>" + "<a" * 100_000
        start = time.perf_counter()
        self.assertEqual(strip_tags(html), " " + "<a" * 100_000)
        self.assertLess(time.perf_counter() - start, 1)


class TestRequiredLiteral(unittest.TestCase):
    def test_literal_of_pattern(self):
        for pattern, expected in {
            "python": "python",
            "(?<![a-zA-Z0-9])AI(?![a-zA-Z0-9])": "ai",
            r"node\.?js": "node",
            r"chat\s*gpt": "chat",
            "データ分析": "データ分析",
            r"power\s*(?:platform|apps)": "power",
            # nothing that every match contains
            "foo|bar": "",
            "(?:foo)?": "",
            "[ab]": "",
            # case variants that fold() doesn't cover
            "σ": "",
        }.items():
            with self.subTest(pattern=pattern):
                self.assertEqual(required_literal(pattern), expected)

    def test_every_dictionary_pattern_has_a_literal(self):
        # Without one, the pattern runs against every description.
        for keyword, patterns in KeywordExtractor().rules:
            for literal, pattern in patterns:
                with self.subTest(keyword=keyword, pattern=pattern.pattern):
                    self.assertNotEqual(literal, "")

    def test_fold_covers_every_case_variant_of_ascii(self):
        characters = "".join(map(chr, range(sys.maxunicode + 1)))
        for letter in "abcdefghijklmnopqrstuvwxyz":
            for variant in re.findall(letter, characters, re.IGNORECASE):
                self.assertEqual(fold(variant), letter)


class TestEventKeywords(unittest.TestCase):
    def test_from_json_inherits_keywords(self):
        data = {
            "uid": "event_1@example.com",
            "title": "Event 1",
            "event_url": "https://example.com/event/1",
            "started_at": "2026-07-01T19:00:00+09:00",
            "ended_at": "2026-07-01T21:00:00+09:00",
            "updated_at": "2026-07-01T00:00:00+09:00",
            "open_status": "close",
            "keywords": ["Python", "初心者歓迎"]
        }

        event = Event.from_json(data)

        self.assertEqual(event.keywords, ["Python", "初心者歓迎"])

    def test_from_json_without_keywords(self):
        data = {
            "uid": "event_1@example.com",
            "title": "Event 1",
            "event_url": "https://example.com/event/1",
            "started_at": "2026-07-01T19:00:00+09:00",
            "ended_at": "2026-07-01T21:00:00+09:00",
            "updated_at": "2026-07-01T00:00:00+09:00",
            "open_status": "close"
        }

        event = Event.from_json(data)

        self.assertIsNone(event.keywords)

    def test_from_json_sanitizes_non_string_keywords(self):
        data = {
            "uid": "event_1@example.com",
            "title": "Event 1",
            "event_url": "https://example.com/event/1",
            "started_at": "2026-07-01T19:00:00+09:00",
            "ended_at": "2026-07-01T21:00:00+09:00",
            "updated_at": "2026-07-01T00:00:00+09:00",
            "open_status": "close",
            "keywords": [123, "Python", None]
        }

        event = Event.from_json(data)

        self.assertEqual(event.keywords, ["Python"])

    def test_from_json_with_invalid_keywords(self):
        base = {
            "uid": "event_1@example.com",
            "title": "Event 1",
            "event_url": "https://example.com/event/1",
            "started_at": "2026-07-01T19:00:00+09:00",
            "ended_at": "2026-07-01T21:00:00+09:00",
            "updated_at": "2026-07-01T00:00:00+09:00",
            "open_status": "close"
        }

        # non-list and empty keywords fall back to extraction (None)
        for keywords in ["Python", 123, {}, [], [123, None]]:
            event = Event.from_json({**base, "keywords": keywords})
            self.assertIsNone(event.keywords)

    def test_to_json_contains_keywords(self):
        event = make_event(title="Event 1", keywords=["Python"])

        data = Event.to_json(event)

        self.assertEqual(data["keywords"], ["Python"])

    def test_contains_keyword_matches_keywords(self):
        event = make_event(title="Event 1", keywords=["Python", "初心者歓迎"])

        self.assertTrue(event.contains_keyword("Python"))
        self.assertTrue(event.contains_keyword("初心者歓迎"))
        self.assertFalse(event.contains_keyword("Ruby"))


if __name__ == "__main__":
    unittest.main()

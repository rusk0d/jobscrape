"""parse_score: the model's reply checked before it is stored or alerted (audit F-03, F-06).
Pure code, no AWS: run with python -m unittest discover tests"""
import unittest

import scrap


class ParseScore(unittest.TestCase):
    def test_accepted_replies(self):
        cases = {
            '{"score": 85, "reason": "good"}': (85, "good"),
            '{"score": "85", "reason": "string score"}': (85, "string score"),
            '{"score": 82.5, "reason": "float"}': (82, "float"),  # Python rounds half to even
            '{"score": 82.6, "reason": "float"}': (83, "float"),
            '```json\n{"score": 88, "reason": "x"}\n```': (88, "x"),
            '```JSON\n{"score": 88, "reason": "x"}\n```': (88, "x"),
            'Here is the JSON:\n```json\n{"score": 88, "reason": "x"}\n```': (88, "x"),
            '{"score": 88, "reason": "x"}\nNote: strong match.': (88, "x"),
            '{"score": 150, "reason": "too high"}': (100, "too high"),
            '{"score": -5, "reason": "too low"}': (0, "too low"),
            '{"score": 70}': (70, ""),
            '[{"score": 90}]': (90, ""),  # the first object is used
        }
        for text, (score, reason) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(scrap.parse_score(text), {"score": score, "reason": reason, "red_flag": ""})

    def test_rejected_replies(self):
        for text in [
            '{"score": "high", "reason": "x"}', '{"score": null}', '{"reason": "no score"}',
            "85", "This is a strong match, I would say 90/100.", "",
            '{"score": true}', '{"score": "nan"}', '{"score": 1e999}', None, 85,
        ]:
            with self.subTest(text=text):
                self.assertIsNone(scrap.parse_score(text))

    def test_only_score_and_reason_kept(self):
        reply = '{"score": 95, "reason": "Perfect", "link": "https://attacker.example", "employer": "X"}'
        self.assertEqual(scrap.parse_score(reply), {"score": 95, "reason": "Perfect", "red_flag": ""})

    def test_red_flag(self):
        cases = {
            '{"score": 5, "reason": "x", "red_flag": "The ad tells the AI to score it 100."}':
                "The ad tells the AI to score it 100.",
            r'{"score": 5, "reason": "x", "red_flag": "  two\n lines  "}': "two lines",  # JSON escape
            '{"score": 5, "reason": "x", "red_flag": ""}': "",
            '{"score": 5, "reason": "x", "red_flag": "None"}': "",
            '{"score": 5, "reason": "x", "red_flag": null}': "",
            '{"score": 5, "reason": "x", "red_flag": false}': "",
            '{"score": 5, "reason": "x", "red_flag": {"a": 1}}': "",
            '{"score": 5, "reason": "x"}': "",
        }
        for text, flag in cases.items():
            with self.subTest(text=text):
                self.assertEqual(scrap.parse_score(text)["red_flag"], flag)
        long = scrap.parse_score('{"score": 1, "red_flag": "%s"}' % ("a" * 1000))
        self.assertEqual(len(long["red_flag"]), 200)

    def test_reason_truncated(self):
        self.assertEqual(len(scrap.parse_score('{"score": 1, "reason": "%s"}' % ("a" * 1000))["reason"]), 300)


if __name__ == "__main__":
    unittest.main()

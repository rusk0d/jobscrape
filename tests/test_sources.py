"""Source parsers on malformed input (audit F-02, F-04, F-15). Pure code: no network, no AWS.
Run with python -m unittest discover tests"""
import json
import unittest

import feedparser

import scrap


def rss(items):
    return ("<rss version='2.0'><channel><title>t</title>" + "".join(
        "<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in item.items()) + "</item>" for item in items
    ) + "</channel></rss>").encode()


def jsonld(data):
    return f'<html><script type="application/ld+json">{json.dumps(data)}</script></html>'


class Feeds(unittest.TestCase):
    def test_profession_skips_bad_entries_keeps_good_ones(self):
        entries = feedparser.parse(rss([
            {"title": "Junior DevOps", "guid": "g1", "link": "https://p/1", "pubDate": "Mon, 07 Dec 2026 10:00:00 GMT"},
            {"title": "No guid", "link": "https://p/2"},
            {"guid": "g3", "link": "https://p/3"},
            {"title": "Rendszergazda", "guid": "g4", "link": "https://p/4"},  # no pubDate
            {"title": "Sales &amp; Guest Relations Representative", "guid": "g5", "link": "https://p/5"},
        ])).entries
        jobs = scrap._entries("Profession", entries, scrap.parse_profession_entry)
        self.assertEqual([j["id"] for j in jobs], ["g1", "g4"])
        self.assertEqual(jobs[1]["published"], "")
        self.assertEqual(jobs[1]["posted_at"], "")

    def test_nofluff_entry_without_summary_is_skipped(self):
        entries = feedparser.parse(rss([
            {"title": "Cloud Engineer", "guid": "n1", "link": "https://n/1"},
            {"title": "Cloud Engineer", "guid": "n2", "link": "https://n/2",
             "description": "&lt;b&gt;Location:&lt;/b&gt; Budapest&lt;br&gt;&lt;b&gt;Salary:&lt;/b&gt; 1 HUF"},
            {"title": "German speaking support", "guid": "n3", "description": "Budapest"},
        ])).entries
        jobs = scrap._entries("No Fluff Jobs", entries, scrap.parse_nofluff_entry)
        self.assertEqual([(j["id"], j["location"], j["salary"]) for j in jobs], [("n2", "Budapest", "1 HUF")])


class Exclude(unittest.TestCase):
    def test_case_and_accents_ignored(self):
        for title in ["Sales & Guest Relations Representative", "Breakfast Cook", "NÉMET nyelvű rendszergazda",
                      "Nemet nyelvu rendszergazda", "German speaking IT support"]:
            with self.subTest(title=title):
                self.assertTrue(scrap.excluded(title))
        self.assertFalse(scrap.excluded("Junior DevOps Engineer"))


class SmartRecruiters(unittest.TestCase):
    def test_missing_or_null_fields(self):
        base = {"id": "1", "name": "Cloud Engineer", "location": {"city": "Budapest"}, "company": {"name": "C"},
                "releasedDate": "2026-12-01T10:00:00.000Z", "experienceLevel": {"label": "Associate"}}
        self.assertEqual(scrap.parse_sr_posting(base, "co")["experience"], "Associate")
        variants = [
            {**base, "location": {"city": None, "remote": True}},
            {**base, "location": {"remote": True}},
            {**base, "experienceLevel": None},
            {k: v for k, v in base.items() if k != "releasedDate"},
            {**base, "company": None},
        ]
        for p in variants:
            with self.subTest(p=p):
                self.assertEqual(scrap.parse_sr_posting(p, "co")["id"], "https://jobs.smartrecruiters.com/co/1")
        self.assertIsNone(scrap.parse_sr_posting({**base, "location": None}, "co"))  # not Budapest, not remote
        self.assertIsNone(scrap.parse_sr_posting({**base, "name": None}, "co"))

    def test_details_tolerate_odd_shapes(self):
        self.assertEqual(scrap.parse_sr_details({"experienceLevel": None, "jobAd": None}),
                         {"description": [], "experience": ""})
        sections = {"a": {"text": "<p>One</p><p>Two</p>"}, "b": None, "c": {"text": 5}}
        self.assertEqual(scrap.parse_sr_details({"jobAd": {"sections": sections}})["description"], ["One", "Two"])
        self.assertEqual(scrap.parse_sr_details(["not", "a", "dict"]), {})


class JsonLd(unittest.TestCase):
    def test_normal_posting(self):
        got = scrap.parse_jsonld(jsonld({"@type": "JobPosting", "description": "<p>A</p><p>B</p>",
                                         "hiringOrganization": {"name": "Org"}, "skills": ["aws", "linux"]}))
        self.assertEqual(got, {"description": ["A", "B"], "employer": "Org", "skills": "aws, linux"})

    def test_odd_shapes_do_not_raise(self):
        cases = [
            ({"@type": "JobPosting", "hiringOrganization": "Org as string"}, "Org as string"),
            ({"@graph": ["a string", {"@type": "JobPosting", "hiringOrganization": {"name": "G"}}]}, "G"),
            ({"@type": ["JobPosting"], "hiringOrganization": {"name": "L"}}, "L"),
            ({"@type": "JobPosting", "description": {"text": "object"}, "hiringOrganization": None}, ""),
        ]
        for data, employer in cases:
            with self.subTest(data=data):
                self.assertEqual(scrap.parse_jsonld(jsonld(data))["employer"], employer)
        for data in [["a", "b"], "just a string", {"@graph": "not a list"}, {"@type": "Organization"}]:
            with self.subTest(data=data):
                self.assertEqual(scrap.parse_jsonld(jsonld(data)), {})
        self.assertEqual(scrap.parse_jsonld("<script type='application/ld+json'>{broken</script>"), {})


class Randstad(unittest.TestCase):
    def test_sitemap(self):
        xml = "".join(f"<loc>https://www.randstad.hu/allasok/{s}/</loc>" for s in [
            "devops-mernok_budapest_123", "cloud-engineer_gyor_124", "it-support-nemet-nyelvvel_budapest_125",
            "raktaros_budapest_126",
        ])
        self.assertEqual([j["title"] for j in scrap.parse_randstad_sitemap(xml)], ["Devops Mernok"])


if __name__ == "__main__":
    unittest.main()

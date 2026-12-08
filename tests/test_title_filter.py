"""The title filter before scoring (Aira roadmap R-11). Pure code, no AWS: run with
python -m unittest discover tests"""
import unittest

import scrap

SKIPPED = [
    "Senior Cloud Engineer", "Sr. DevOps Engineer", "Lead Platform Engineer", "Principal Architect",
    "Cloud Solution Architect", "Head of Infrastructure", "IT Vezető", "Java Fejlesztő", ".NET Developer",
    "C++ fejlesztő", "Backend Developer (Python)", "Full Stack Engineer", "Databricks Data Engineer",
    "SAP Basis Consultant", "Salesforce Admin", "Business Analyst", "Azure Expert", "Staff SRE",
]
SCORED = [
    "Junior DevOps Engineer", "Medior Cloud Engineer", "Rendszergazda", "Alkalmazásüzemeltető (webes)",
    "Linux rendszermérnök", "Azure Infrastructure Engineer", "Security Operations Engineer", "IT Gyakornok",
    "Diákmunka – IT support", "Cloud Account Manager", "Infrastructure Engineer – SRC team",
    "Leadership-free DevOps role",  # "lead" only as a whole word
    "Netlify engineer", "Network engineer",  # ".net" only as its own token
    "",
]


class TitleFilter(unittest.TestCase):
    def test_skipped_titles(self):
        for title in SKIPPED:
            with self.subTest(title=title):
                self.assertTrue(scrap.skip_title(title))

    def test_scored_titles(self):
        for title in SCORED:
            with self.subTest(title=title):
                self.assertFalse(scrap.skip_title(title))


if __name__ == "__main__":
    unittest.main()

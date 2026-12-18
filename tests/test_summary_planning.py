"""Source grouping preserves evidence, structure and estimated input space."""

import re
import unittest
from unittest.mock import patch

from langchain_core.documents import Document

from services.documents import summarization as summary
from services.documents.summary_planning import groups_by_budget, source_groups_by_budget
from utils.token_utils import estimate_tokens


class SourceGroupingTests(unittest.TestCase):
    @staticmethod
    def bodies(groups):
        return "".join(re.sub(r"^\[Source unit [^\n]*\]\n", "", part)
                       for group in groups for part in group)

    def test_heading_free_documents_keep_existing_grouping(self):
        items = ["Plain text. " * 130, "More source. " * 70]
        self.assertEqual(source_groups_by_budget(items, 256), groups_by_budget(items, 256))

    def test_article_and_conditions_stay_together_across_pages(self):
        first = "[Page 1]\nĐiều 6. Conditions\nQualify if ANY of:\na) condition A;"
        second = "[Page 2]\nb) condition B.\nĐiều 7. Amount\nUp to 100% of eligible cost."
        groups = source_groups_by_budget([first, second], 256)
        parts = [part for group in groups for part in group]
        conditions = next(part for part in parts if "Qualify if ANY" in part)
        self.assertIn("b) condition B.", conditions)
        self.assertIn("pages 1-2", conditions.splitlines()[0])
        self.assertNotIn("Điều 7. Amount\n", conditions)
        self.assertEqual(self.bodies(groups), first + "\n\n" + second)

    def test_page_marker_before_heading_belongs_to_that_article(self):
        items = ["[Page 1]\nArticle 1. Scope\nFirst rule.", "[Page 2]\nArticle 2. Dates\nSecond rule."]
        parts = [part for group in source_groups_by_budget(items, 256) for part in group]
        self.assertIn("pages 1;", parts[0].splitlines()[0])
        self.assertIn("pages 2;", parts[1].splitlines()[0])
        self.assertEqual(self.bodies([parts]), "\n\n".join(items))

    def test_ocr_accents_missing_spaces_and_chapters_are_recognized(self):
        source = "[Page 1]\nChuong I\nOpening.\nDiéu6. Tiêu chí\nMột trong các điều kiện.\nMục1\nRules."
        groups = source_groups_by_budget([source], 256)
        self.assertEqual(len([part for group in groups for part in group]), 3)
        self.assertEqual(self.bodies(groups), source)

    def test_prose_and_numbered_clauses_are_not_section_boundaries(self):
        source = "[Page 1]\nĐiều 7. Nguồn nhân lực\n1. Người tham gia:\na) điều kiện;\nchương trình đào tạo.\n2. Hỗ trợ."
        parts = [part for group in source_groups_by_budget([source], 256) for part in group]
        self.assertEqual(len(parts), 1)
        self.assertEqual(self.bodies([parts]), source)

    def test_oversized_section_repeats_locator_without_losing_whitespace(self):
        source = "[Page 18]\nArticle 23. Lending\n" + ("  Rule; exact condition.  \n\n" * 100) + "\tFinal rule.\n"
        groups = source_groups_by_budget([source], 256)
        parts = [part for group in groups for part in group]
        self.assertGreater(len(parts), 1)
        labels = {part.splitlines()[0] for part in parts}
        self.assertEqual(len(labels), 1)
        self.assertIn("pages 18", next(iter(labels)))
        self.assertEqual(self.bodies(groups), source)
        self.assertTrue(all(estimate_tokens("\n\n".join(group)) <= 256 for group in groups))

    def test_long_word_can_split_without_loss(self):
        source = "# A heading\n" + "x" * 5000
        groups = source_groups_by_budget([source], 256)
        self.assertEqual(self.bodies(groups), source)
        self.assertTrue(all(estimate_tokens("\n\n".join(group)) <= 256 for group in groups))

    def test_small_budget_rejects_source_metadata_overflow(self):
        with self.assertRaisesRegex(ValueError, "source context"):
            source_groups_by_budget(["Article 1. Heading\ntext"], 1)

    def test_map_pipeline_uses_source_locators_and_original_qualifiers(self):
        source = "[Page 5]\nĐiều 6. Conditions\nANY one criterion; allocation ABOVE the statutory minimum.\n"
        source += "Context for this rule. " * 100
        source += "\n[Page 28]\nĐiều 28. Effective date\nEffective 01/02/2027."
        settings = summary.SummarySettings(input_tokens=1100, reduce_tokens=2000,
                                           framing_tokens=32, workers=1, stagger_seconds=0)
        with patch.object(summary, "_invoke", return_value="[page 5] faithful note") as invoke:
            result = summary._execute_map_reduce([Document(page_content=source)], object(), settings, "auto", None)
        self.assertEqual(result.status, "completed")
        prompts = [call.args[1] for call in invoke.call_args_list if call.args[2] == "map"]
        self.assertTrue(prompts)
        self.assertTrue(all("[Source unit" in prompt for prompt in prompts))
        joined = "\n".join(prompts)
        self.assertIn("ANY one criterion; allocation ABOVE the statutory minimum.", joined)
        self.assertIn("Effective 01/02/2027.", joined)


if __name__ == "__main__":
    unittest.main()

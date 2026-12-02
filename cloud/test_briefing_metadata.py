"""Offline tests for briefing metadata extraction."""

import unittest

from cloud.briefing_metadata import extract_briefing_metadata


def make_briefing(title="Market outlook", summary="Markets rose.[^1]"):
    return (
        f"# {title}\n\n"
        "*As of: October 27, 2026*\n\n"
        "## Executive Summary\n\n"
        f"{summary}\n\n"
        "## Market Snapshot\n\n"
        "Other briefing content.\n\n"
        "## Sources\n\n"
        "[^1]: https://example.com/report\n"
    )


class BriefingMetadataTests(unittest.TestCase):

    def test_omits_trailing_source_link_after_footnotes(self):
        markdown = make_briefing(
            summary=(
                "Markets rose.[^1][^2] "
                "([example.com](https://example.com/report))"
            ),
        )
        self.assertEqual(
            extract_briefing_metadata(markdown)["summary"],
            "Markets rose.",
        )

    def test_extracts_only_title_and_summary(self):
        self.assertEqual(
            extract_briefing_metadata(make_briefing()),
            {
                "title": "Market outlook",
                "summary": "Markets rose.",
            },
        )

    def test_removes_formatting_and_repeated_footnotes(self):
        markdown = make_briefing(
            title="**Markets** look ahead",
            summary=(
                "**Stocks** rose while *bonds* fell.[^1][^2]\n"
                "The `outlook` remains uncertain."
            ),
        )
        self.assertEqual(
            extract_briefing_metadata(markdown),
            {
                "title": "Markets look ahead",
                "summary": (
                    "Stocks rose while bonds fell. "
                    "The outlook remains uncertain."
                ),
            },
        )

    def test_preserves_numbers_punctuation_and_unicode(self):
        summary = "AI’s $63 billion deal lifted shares 0.60%—with caveats.[^1]"
        self.assertEqual(
            extract_briefing_metadata(make_briefing(summary=summary))["summary"],
            "AI’s $63 billion deal lifted shares 0.60%—with caveats.",
        )

    def test_accepts_windows_line_endings(self):
        markdown = make_briefing()
        self.assertEqual(
            extract_briefing_metadata(markdown.replace("\n", "\r\n")),
            extract_briefing_metadata(markdown),
        )

    def test_rejects_missing_or_duplicate_headings(self):
        markdown = make_briefing()
        invalid = [
            markdown.replace("# Market outlook", "Market outlook"),
            markdown.replace("## Executive Summary", "## Overview"),
            "# Another title\n\n" + markdown,
            markdown + "\n## Executive Summary\n\nAnother summary.",
        ]
        for value in invalid:
            with self.subTest(markdown=value):
                with self.assertRaises(ValueError):
                    extract_briefing_metadata(value)

    def test_rejects_invalid_summary_content(self):
        for summary in (
            "",
            "First paragraph.\n\nSecond paragraph.",
            "- A list item.",
            "[A source](https://example.com)",
            "A named footnote.[^source]",
            "<strong>Raw HTML</strong>",
        ):
            with self.subTest(summary=summary):
                with self.assertRaises(ValueError):
                    extract_briefing_metadata(make_briefing(summary=summary))

    def test_rejects_missing_input(self):
        for value in (None, "", "   "):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    extract_briefing_metadata(value)


if __name__ == "__main__":
    unittest.main()
from __future__ import annotations

import unittest

from feedloom.mute_rules import matches


class MuteRulesTest(unittest.TestCase):
    def test_matches_case_insensitive_keyword_in_title_or_available_body(self) -> None:
        articles = [
            {"title": "FeedLoom 发布更新"},
            {"title": "市场动态", "summary": "FeedLoom 发布更新"},
            {"title": "研发动态", "content": "FeedLoom 发布更新"},
            {"title": "工程进展", "fulltext_text": "FeedLoom 发布更新"},
        ]
        rule = {"keyword": "  feedloom "}

        self.assertEqual([matches(rule, article) for article in articles], [True] * 4)
        self.assertFalse(matches(rule, {"title": "无关更新", "summary": None}))

    def test_matches_body_without_changing_original_article_data(self) -> None:
        article = {
            "title": "市场观察",
            "summary": "简短摘要",
            "content": "正文中的目标词和原始格式 <保留>。",
            "fulltext_text": "缓存全文",
            "duplicate_sources": [{"feed_id": "feed-a", "title": "市场观察"}],
        }
        original = {
            **article,
            "duplicate_sources": [dict(source) for source in article["duplicate_sources"]],
        }

        self.assertTrue(matches({"keyword": "目标词"}, article))
        self.assertEqual(article, original)

    def test_body_match_respects_source_scope_and_merged_sources(self) -> None:
        article = {
            "feed_id": "feed-a",
            "title": "市场观察",
            "content": "正文关键词命中",
            "duplicate_merged": True,
            "duplicate_sources": [{"feed_id": "feed-b", "title": "市场观察"}],
        }

        self.assertTrue(matches({"keyword": "关键词", "feed_id": "feed-a"}, article))
        self.assertTrue(matches({"keyword": "关键词", "feed_id": "feed-b"}, article))
        self.assertFalse(matches({"keyword": "关键词", "feed_id": "feed-c"}, article))


if __name__ == "__main__":
    unittest.main()

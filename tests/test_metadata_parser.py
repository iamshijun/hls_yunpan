"""app/utils/metadata_parser.py —— key:value 解析、label/tag 合并去重。"""
import unittest

from app.utils.metadata_parser import parse_metadata


class ParseMetadataTest(unittest.TestCase):
    def test_basic_key_value(self):
        data = parse_metadata("title: Hello World\nyear: 2024")
        self.assertEqual(data, {"title": "Hello World", "year": "2024"})

    def test_comments_and_blank_lines_skipped(self):
        data = parse_metadata("# 注释\n\nkey: value\n   \n")
        self.assertEqual(data, {"key": "value"})

    def test_equals_separator_supported(self):
        self.assertEqual(parse_metadata("title=Hello"), {"title": "Hello"})

    def test_equals_wins_over_colon(self):
        # 值里含 URL 时不能被 `:` 先切断
        data = parse_metadata("cover: http://example.com/a.jpg")
        self.assertEqual(data["cover"], "http://example.com/a.jpg")
        data = parse_metadata("cover=http://example.com/a.jpg")
        self.assertEqual(data["cover"], "http://example.com/a.jpg")

    def test_comma_value_becomes_list(self):
        data = parse_metadata("cast: Alice, Bob ,,Carol,")
        self.assertEqual(data["cast"], ["Alice", "Bob", "Carol"])

    def test_single_value_stays_string(self):
        data = parse_metadata("cast: Alice")
        self.assertEqual(data["cast"], "Alice")

    def test_label_and_tag_merge_into_tags(self):
        data = parse_metadata("label: 剧情\ntag: 悬疑, 犯罪\nlabel: 2023")
        self.assertEqual(data["tags"], ["剧情", "悬疑", "犯罪", "2023"])
        self.assertNotIn("label", data)
        self.assertNotIn("tag", data)

    def test_tags_deduplicated_preserving_order(self):
        data = parse_metadata("tag: b, a\ntag: a, c")
        self.assertEqual(data["tags"], ["b", "a", "c"])

    def test_no_tags_key_when_absent(self):
        self.assertNotIn("tags", parse_metadata("title: x"))

    def test_empty_tag_value_ignored(self):
        data = parse_metadata("tag:\ntitle: x")
        self.assertNotIn("tags", data)
        self.assertEqual(data["title"], "x")

    def test_empty_value_kept_as_empty_string(self):
        self.assertEqual(parse_metadata("title:"), {"title": ""})

    def test_keys_lowercased(self):
        self.assertEqual(parse_metadata("TITLE: x"), {"title": "x"})

    def test_later_duplicate_key_wins(self):
        self.assertEqual(parse_metadata("title: a\ntitle: b"), {"title": "b"})

    def test_line_without_separator_ignored(self):
        self.assertEqual(parse_metadata("garbage line\ntitle: x"), {"title": "x"})

    def test_line_starting_with_separator_ignored(self):
        self.assertEqual(parse_metadata(": value\ntitle: x"), {"title": "x"})

    def test_empty_input(self):
        self.assertEqual(parse_metadata(""), {})


if __name__ == "__main__":
    unittest.main()

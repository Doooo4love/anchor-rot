import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from anchor_rot import collect_anchors, scan, slugify  # noqa: E402
from anchor_rot.cli import main  # noqa: E402


class SlugTests(unittest.TestCase):
    def test_plain_heading(self):
        self.assertEqual(slugify("Getting started"), "getting-started")

    def test_punctuation_stripped(self):
        self.assertEqual(slugify("What's new?"), "whats-new")
        self.assertEqual(slugify("Version 1.2.3"), "version-123")
        self.assertEqual(slugify("Hello, world!"), "hello-world")

    def test_ampersand_leaves_double_hyphen(self):
        # GitHub drops the & but both spaces become hyphens.
        self.assertEqual(slugify("Foo & Bar"), "foo--bar")

    def test_plus_and_hash_dropped(self):
        self.assertEqual(slugify("C++ and C#"), "c-and-c")

    def test_underscore_kept(self):
        self.assertEqual(slugify("snake_case stuff"), "snake_case-stuff")

    def test_existing_hyphen_kept(self):
        self.assertEqual(slugify("well-known thing"), "well-known-thing")

    def test_inline_formatting_removed(self):
        self.assertEqual(slugify("Using `pip install` **now**"),
                         "using-pip-install-now")
        self.assertEqual(slugify("See [the guide](guide.md)"), "see-the-guide")

    def test_unicode_letters_kept(self):
        self.assertEqual(slugify("Änderungen"), "änderungen")
        self.assertEqual(slugify("快速 开始"), "快速-开始")

    def test_emoji_dropped_leaving_hyphen(self):
        # Matches GitHub: the emoji goes, the space after it stays.
        self.assertEqual(slugify("\U0001F680 Release notes"),
                         "-release-notes")

    def test_duplicate_headings_get_suffixes(self):
        anchors = collect_anchors("# Install\n\n## Install\n\n## Install\n")
        self.assertEqual(anchors, {"install", "install-1", "install-2"})

    def test_literal_suffix_collision(self):
        # "Install 1" after two "Install" headings cannot take install-1.
        anchors = collect_anchors(
            "# Install\n\n# Install\n\n# Install 1\n")
        self.assertIn("install-1", anchors)
        self.assertIn("install-1-1", anchors)

    def test_setext_headings(self):
        anchors = collect_anchors("Big title\n=========\n\n"
                                  "Smaller\n-------\n")
        self.assertEqual(anchors, {"big-title", "smaller"})

    def test_closing_hashes_ignored(self):
        self.assertEqual(collect_anchors("## Install ##\n"), {"install"})

    def test_heading_in_code_fence_ignored(self):
        anchors = collect_anchors("# Real\n\n```\n# Fake\n```\n")
        self.assertEqual(anchors, {"real"})

    def test_html_anchor_counts(self):
        anchors = collect_anchors('# Hi\n\n<a name="old-anchor"></a>\n')
        self.assertIn("old-anchor", anchors)

    def test_front_matter_not_a_heading(self):
        anchors = collect_anchors("---\ntitle: Hi\n---\n\n# Real\n")
        self.assertEqual(anchors, {"real"})


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def kinds(self, result):
        return [f.kind for f in result.findings]

    def test_clean_file_passes(self):
        self.write("README.md",
                   "# Hi\n\n[there](#hi) and [other](other.md#there)\n")
        self.write("other.md", "# There\n")
        result = scan([self.root])
        self.assertEqual(result.findings, [])
        self.assertEqual(result.files_checked, 2)

    def test_broken_relative_link(self):
        self.write("README.md", "# Hi\n\n[gone](missing.md)\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["missing-file"])
        self.assertEqual(result.findings[0].line, 3)
        self.assertEqual(len(result.errors), 1)

    def test_broken_image(self):
        self.write("README.md", "# Hi\n\n![diagram](nope.png)\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["missing-file"])

    def test_broken_in_page_anchor_with_suggestion(self):
        self.write("README.md",
                   "# Getting started\n\n[jump](#getting-start)\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["missing-anchor"])
        self.assertIn("#getting-started", result.findings[0].message)

    def test_anchor_case_sensitive(self):
        self.write("README.md", "# Install\n\n[jump](#Install)\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["missing-anchor"])

    def test_cross_file_anchor_missing(self):
        self.write("README.md", "# Hi\n\n[x](other.md#nope)\n")
        self.write("other.md", "# There\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["missing-anchor"])

    def test_cross_file_anchor_duplicate_heading(self):
        self.write("README.md", "# Hi\n\n[x](other.md#install-1)\n")
        self.write("other.md", "# Install\n\n# Install\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_undefined_reference(self):
        self.write("README.md", "# Hi\n\n[click][nope]\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["undefined-reference"])

    def test_defined_reference_checked_once(self):
        self.write("README.md",
                   "# Hi\n\n[a][x] and [b][x]\n\n[x]: missing.md\n")
        result = scan([self.root])
        # One error at the definition, not one per use.
        self.assertEqual(self.kinds(result), ["missing-file"])
        self.assertEqual(result.findings[0].line, 5)

    def test_collapsed_and_shortcut_references(self):
        self.write("README.md",
                   "# Hi\n\n[guide][] and [guide]\n\n[guide]: other.md\n")
        self.write("other.md", "# Other\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_bracketed_prose_not_flagged(self):
        self.write("README.md", "# Hi\n\nSee [1] and [note] below.\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_unused_and_duplicate_definitions(self):
        self.write("README.md",
                   "# Hi\n\n[a][x]\n\n[x]: other.md\n[x]: other.md\n"
                   "[y]: other.md\n")
        self.write("other.md", "# Other\n")
        result = scan([self.root])
        self.assertEqual(sorted(self.kinds(result)),
                         ["duplicate-definition", "unused-definition"])
        self.assertEqual(result.errors, [])

    def test_footnote_not_a_reference(self):
        self.write("README.md", "# Hi\n\nText.[^1]\n\n[^1]: A note.\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_empty_target(self):
        self.write("README.md", "# Hi\n\n[click]()\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["empty-target"])

    def test_empty_alt_text_is_warning(self):
        self.write("README.md", "# Hi\n\n![](logo.png)\n")
        self.write("logo.png", "not really a png")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["empty-alt"])
        self.assertEqual(result.errors, [])

    def test_placeholder_links(self):
        self.write("README.md",
                   "# Hi\n\n[a](https://example.com/x)\n"
                   "[b](https://github.com/your-username/repo)\n"
                   "[c](path/to/file.md)\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["placeholder"] * 3)
        self.assertEqual(result.errors, [])

    def test_existing_todo_file_not_placeholder(self):
        self.write("README.md", "# Hi\n\n[todo](TODO.md)\n")
        self.write("TODO.md", "# Todo\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_leaked_local_paths(self):
        self.write("README.md",
                   "# Hi\n\n[a](/Users/alice/shot.png)\n"
                   "[b](C:\\Users\\alice\\shot.png)\n"
                   "[c](file:///home/alice/shot.png)\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["local-path"] * 3)

    def test_directory_without_trailing_slash(self):
        (self.root / "docs").mkdir()
        self.write("README.md", "# Hi\n\n[a](docs) [b](docs/)\n")
        result = scan([self.root])
        self.assertEqual(self.kinds(result), ["dir-no-slash"])

    def test_external_links_skipped_not_checked(self):
        self.write("README.md",
                   "# Hi\n\n[a](https://nonexistent.invalid/x) "
                   "[b](mailto:a@b.example) <https://example.org> "
                   "and https://example.net/page in prose\n")
        result = scan([self.root])
        # Nothing is fetched, so nothing here can be an error. The two
        # example.* URLs are placeholder warnings; the real external
        # link is counted as skipped.
        self.assertEqual(result.errors, [])
        self.assertEqual(self.kinds(result), ["placeholder", "placeholder"])
        self.assertEqual(result.external_skipped, 1)

    def test_code_fence_and_inline_code_skipped(self):
        self.write("README.md",
                   "# Hi\n\n```markdown\n[gone](missing.md)\n```\n\n"
                   "Inline: `[gone](missing.md)` and `# not a heading`\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_tilde_fence_skipped(self):
        self.write("README.md", "# Hi\n\n~~~\n[gone](missing.md)\n~~~\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_link_with_title_and_angle_target(self):
        self.write("my file.md", "# Spaced\n")
        self.write("README.md",
                   '# Hi\n\n[a](<my file.md> "the title") '
                   "[b](my%20file.md)\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_query_string_ignored_for_existence(self):
        self.write("logo.png", "x")
        self.write("README.md", "# Hi\n\n![logo](logo.png?raw=true)\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_line_anchor_on_code_file_ignored(self):
        self.write("app.py", "print('hi')\n")
        self.write("README.md", "# Hi\n\n[code](app.py#L1)\n")
        self.assertEqual(scan([self.root]).findings, [])

    def test_case_mismatch_hint(self):
        self.write("Guide.md", "# Guide\n")
        self.write("README.md", "# Hi\n\n[g](guide.md)\n")
        result = scan([self.root])
        if os.path.exists(self.root / "guide.md"):
            self.skipTest("case-insensitive filesystem")
        self.assertEqual(self.kinds(result), ["missing-file"])
        self.assertIn("Guide.md", result.findings[0].message)

    def test_html_link_and_image(self):
        self.write("README.md",
                   '# Hi\n\n<a href="missing.md">x</a> '
                   '<img src="logo.png">\n')
        self.write("logo.png", "x")
        result = scan([self.root])
        self.assertEqual(sorted(self.kinds(result)),
                         ["empty-alt", "missing-file"])

    def test_recursive_and_excludes(self):
        self.write("docs/deep/page.md", "# Page\n\n[gone](missing.md)\n")
        self.write("node_modules/pkg/README.md",
                   "# Pkg\n\n[gone](missing.md)\n")
        result = scan([self.root])
        self.assertEqual(result.files_checked, 1)
        self.assertEqual(self.kinds(result), ["missing-file"])

    def test_missing_path_reported(self):
        result = scan([self.root / "nope"])
        self.assertEqual(self.kinds(result), ["missing-path"])


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main([str(a) for a in args])
        return code, buf.getvalue()

    def test_exit_1_on_errors(self):
        (self.root / "README.md").write_text("# Hi\n\n[x](missing.md)\n")
        code, out = self.run_cli(self.root)
        self.assertEqual(code, 1)
        self.assertIn("README.md:3", out)
        self.assertIn("1 error(s)", out)

    def test_exit_0_when_clean(self):
        (self.root / "README.md").write_text("# Hi\n\n[x](#hi)\n")
        code, _out = self.run_cli(self.root)
        self.assertEqual(code, 0)

    def test_strict_turns_warnings_into_failure(self):
        (self.root / "logo.png").write_text("x")
        (self.root / "README.md").write_text("# Hi\n\n![](logo.png)\n")
        self.assertEqual(self.run_cli(self.root)[0], 0)
        self.assertEqual(self.run_cli("--strict", self.root)[0], 1)

    def test_exit_2_on_missing_path(self):
        code, _out = self.run_cli(self.root / "nope")
        self.assertEqual(code, 2)

    def test_json_output(self):
        (self.root / "README.md").write_text("# Hi\n\n[x](missing.md)\n")
        code, out = self.run_cli("--json", self.root)
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data["errors"], 1)
        self.assertEqual(data["findings"][0]["kind"], "missing-file")
        self.assertEqual(data["findings"][0]["line"], 3)


if __name__ == "__main__":
    unittest.main()

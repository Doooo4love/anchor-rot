# anchor-rot

You rename a heading in your README from "Quick start" to "Getting
started", update the table of contents entry you remember, and ship it.
The other two places that linked to `#quick-start` still render
perfectly. GitHub shows no warning, the Markdown is valid, and the
links just quietly stop going anywhere. Same story when a docs file
moves and half the relative links pointing at it go stale, or when a
reference-style link loses its definition in an edit and starts
rendering as literal bracketed text.

anchor-rot checks your Markdown for exactly that kind of rot: broken
relative links and images, dead in-page and cross-file anchors,
undefined reference labels, empty targets, leaked absolute paths from
somebody's laptop, and template placeholders nobody filled in. It is
deliberately offline. It makes no network calls at all, so external
links are counted as skipped and never fetched. That is the point:
the check is fast, deterministic, and safe to run in CI without
flaking every time some third-party site has a bad day. If you want
your external URLs verified, there are good tools for that; this is
not one of them.

Standard-library Python 3.9+, no dependencies, read-only.

It's not on PyPI. Clone it and install from source:

```bash
git clone https://github.com/Doooo4love/anchor-rot
cd anchor-rot
pip install .
anchor-rot /path/to/your/repo
```

Or skip the install and run it from the checkout:

```bash
python3 -m anchor_rot /path/to/your/repo
```

## What it looks like

There's a small fake docs tree in `examples/` with one of almost every
problem in it, plus a few links that look broken but aren't (the ones
inside code fences and inline code, which anchor-rot ignores). Running
`python3 -m anchor_rot examples` gives:

```
anchor-rot: examples

examples/README.md
  examples/README.md:12: error: anchor #quick-start does not match any heading in this file: #quick-start
  examples/README.md:15: error: anchor #upgrading does not match any heading in examples/docs/guide.md: docs/guide.md#upgrading
  examples/README.md:19: error: link target does not exist: CHANGELOG.md (looked for examples/CHANGELOG.md)
  examples/README.md:21: error: reference link [missing reference][nope] has no definition; it renders as literal text
  examples/README.md:25: warning: image has empty alt text: ![](assets/logo.svg)
  examples/README.md:27: error: image target does not exist: assets/architecture.png (looked for examples/assets/architecture.png)
  examples/README.md:41: error: link has an empty target: []() goes nowhere
  examples/README.md:42: warning: link target looks like a placeholder that was never filled in: https://example.com/docs
  examples/README.md:43: warning: link target looks like a placeholder that was never filled in: https://github.com/your-username/example-project
  examples/README.md:44: error: link target looks like an absolute path from someone's machine, leaked into the docs: /Users/alice/Desktop/screenshot.png
  examples/README.md:45: warning: link target is a directory without a trailing slash: docs (use docs/)
  examples/README.md:59: warning: reference [unused] is defined but never used

examples/docs/guide.md
  examples/docs/guide.md:11: error: anchor #install-2 does not match any heading in this file: #install-2; did you mean #install-1?
  examples/docs/guide.md:17: error: anchor #foo-bar does not match any heading in this file: #foo-bar; did you mean #foo--bar?
  examples/docs/guide.md:25: error: anchor #quick-start does not match any heading in examples/README.md: ../README.md#quick-start

2 file(s) checked, 10 error(s), 5 warning(s), 1 external link(s) skipped (not checked: no network)
```

Exit code is 1 when there are errors, 0 when clean, 2 if you point it
at a path that doesn't exist. Warnings don't fail the run unless you
pass `--strict`. There's also `--json` if you want to feed the results
into something else, and `--exclude` (repeatable) for directories you
don't want scanned. `node_modules`, `.git`, virtualenvs, and other
hidden directories are skipped by default.

## What it checks

Errors:

- Relative links and images whose target file doesn't exist. If a
  file with different casing exists (`Guide.md` vs `guide.md`), it
  says so, because that one works on your Mac and breaks on Linux CI.
- In-page anchors (`#some-heading`) that match no heading in the file.
- Cross-file anchors (`docs/guide.md#install`) where the file exists
  but the heading doesn't.
- Reference-style links with no definition (`[text][label]`), which
  render as literal text instead of a link.
- Empty targets: `[]()`.
- Absolute local paths leaked into docs, like `/Users/alice/...`,
  `C:\Users\alice\...`, `~/...`, or `file://` URLs.

Warnings:

- Images with empty alt text. Sometimes that's deliberate for
  decorative images, which is why it's a warning.
- Placeholder targets that were never filled in: `example.com`,
  `your-username`, `path/to/file.md`, a `TODO` target, and friends.
  An existing `TODO.md` is a real file and is left alone.
- Links to a directory without a trailing slash.
- Reference definitions that are duplicated or never used.
- A bare `#` target, and links with no visible text.

External `http(s)` links, `mailto:` and friends, and GitHub line
anchors on code files (`app.py#L10`) are counted in the summary as
skipped and otherwise left alone. HTML `<a href>` and `<img src>` are
checked too, and explicit `<a name="...">` anchors count as valid
targets. Percent-encoded paths (`my%20file.md`), angle-bracket
targets, link titles, and query strings like `?raw=true` are handled.

## The anchor rules

Anchors are computed the way GitHub computes them: lowercase the
heading, strip punctuation, turn each space into a hyphen. The
consequences people trip over:

- `What's new?` becomes `#whats-new`
- `Foo & Bar` becomes `#foo--bar` (the ampersand is dropped, but both
  spaces around it become hyphens)
- `snake_case` keeps its underscore
- A repeated heading gets a numeric suffix: the second `Install` is
  `#install-1`, the third `#install-2`
- Anchors are case-sensitive, so `#Install` does not match `Install`

When an anchor is close to a real one, anchor-rot suggests it, which
is usually enough to see what the heading got renamed to.

## Limitations, honestly

The Markdown parsing is regex-based, not a real parser. Fenced code
blocks (backtick and tilde), inline code spans, HTML comments, and
YAML front matter are skipped, and ATX and setext headings are both
understood, but exotic constructs can still fool it: link text with
deeply nested brackets, reference definitions with the target on the
next line, indented code blocks, that sort of thing. Shortcut
reference links (`[label]` with no second bracket) are only treated
as links when the label is actually defined, since otherwise half the
bracketed prose in the world would be flagged.

The slug rules are GitHub's. GitLab, Bitbucket, and various static
site generators slugify slightly differently (duplicate-heading
suffixes are a common difference), so a clean run here means "correct
on GitHub", not "correct everywhere".

Root-relative links (`/docs/guide.md`) are resolved against the
directory you point anchor-rot at, which may not be your repo root if
you scan a subdirectory. And as said up top: nothing external is ever
fetched, so a dead `https://` link sails right through. That's a
trade I'm happy with for a check that runs on every commit.

## License

MIT. See [LICENSE](LICENSE).

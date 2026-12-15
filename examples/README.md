# Example project

A tiny fake docs tree with one of almost every problem anchor-rot
catches. Some links below are fine, some are quietly broken, and a
couple are broken-looking but fine (the ones in code).

## Contents

- [Getting started](#getting-started)
- [Getting started, again](#getting-started-1)
- [What's new?](#whats-new)
- [Quickstart](#quick-start)
- [The guide](docs/guide.md)
- [Installing from the guide](docs/guide.md#install)
- [Upgrading from the guide](docs/guide.md#upgrading)

## Getting started

Read [the changelog](CHANGELOG.md) first, then the
[contributing notes][contrib]. There is also a
[missing reference][nope] that never got defined.

![project logo](assets/logo.svg)

![](assets/logo.svg)

![architecture diagram](assets/architecture.png)

## Getting started

Yes, this heading appears twice on purpose. GitHub gives the second
one the anchor `#getting-started-1`, and the table of contents above
relies on that.

## What's new?

Punctuation is stripped from anchors, so this heading is `#whats-new`.

## Leftovers

- [An empty link]()
- [Placeholder docs](https://example.com/docs)
- [Clone it](https://github.com/your-username/example-project)
- [Screenshot from my machine](/Users/alice/Desktop/screenshot.png)
- [All the docs](docs)
- [All the docs, with slash](docs/)
- [A real external link, skipped on purpose](https://www.python.org/)

Links in code are examples, not links, so these two are ignored:

```markdown
[broken on purpose](does/not/exist.md)
[also broken](#no-such-heading)
```

Same for inline code: `[not a link](missing.md)`.

[contrib]: docs/guide.md
[unused]: docs/guide.md

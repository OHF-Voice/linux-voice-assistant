#!/usr/bin/env python3
"""
Maintains breaking_change.md from the "Breaking change migration" section of pull requests.

The functions are pure (text in, text out) so they can be unit tested. Only `main()` reads
the environment and touches files. Used by the GitHub workflows `breaking-change-log.yml`
(after a merge to main), `gen_changelog.yml` (on release) `pr-labels.yaml` (validation) and `pr-label-apply.yml` (label from the checked type).
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

MIGRATION_HEADING = "Breaking change migration"
BREAKING_CHANGE_TYPE = "breaking-change"
PR_TYPES = (
    BREAKING_CHANGE_TYPE,
    "bugfix",
    "refactor",
    "new-feature",
    "enhancement",
    "maintenance",
    "ci",
    "dependencies",
    "documentation",
)
UNRELEASED_HEADING = "## Unreleased"
DOCUMENT_HEADER = (
    "# Breaking changes\n\n"
    "What users have to change when updating. Entries are added automatically when a pull request labelled "
    "`breaking-change` is merged, newest first, and grouped under the release that shipped them.\n"
)

_TICKED_TYPE = re.compile(r"^\s*-\s*\[x\][^`\n]*`([^`]+)`", re.MULTILINE | re.IGNORECASE)
_LIST_ITEM_START = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_ENTRY_HEADING = re.compile(r"^### #(\d+) ", re.MULTILINE)
_SECTION_HEADING = re.compile(r"^## ", re.MULTILINE)


def extract_migration(body: str) -> Optional[str]:
    """
    Return the text of the "Breaking change migration" section of a PR description.
    :param body: PR description (Markdown).
    :return: The section text, or None when the section is missing or empty (comments only).
    """
    match = re.search(rf"^##[ \t]+{re.escape(MIGRATION_HEADING)}[ \t]*\r?\n", body, re.MULTILINE | re.IGNORECASE)
    if match is None:
        return None
    rest = body[match.end() :]
    next_heading = _SECTION_HEADING.search(rest)
    section = rest[: next_heading.start()] if next_heading else rest
    section = _HTML_COMMENT.sub("", section).replace("\r\n", "\n").strip()
    return section or None


def ticked_types(body: str) -> list[str]:
    """
    Return the "Types of changes" checkboxes that are ticked in a PR description.
    :param body: PR description (Markdown).
    :return: The ticked type names (see PR_TYPES) in the order of the description, without duplicates.
    """
    found: list[str] = []
    for name in _TICKED_TYPE.findall(_join_list_item_lines(body)):
        if name in PR_TYPES and name not in found:
            found.append(name)
    return found


def check_pull_request(body: str) -> list[str]:
    """
    Check the PR description of a pull request.
    :param body: PR description (Markdown).
    :return: The problems found, empty when the description is fine. Exactly one type must be ticked, and the
        "Breaking change" type needs a filled migration section.
    """
    types = ticked_types(body)
    if not types:
        return ["No 'Types of changes' checkbox is ticked in the PR description. Edit the description and tick exactly one box so this PR can be release-noted."]
    if len(types) > 1:
        return [f"Multiple 'Types of changes' checkboxes are ticked ({', '.join(types)}). Tick exactly one."]
    if types[0] == BREAKING_CHANGE_TYPE and extract_migration(body) is None:
        return [f"Breaking changes need a filled '{MIGRATION_HEADING}' section in the PR description."]
    return []


def is_breaking_change(labels: list[str], body: str) -> bool:
    """
    Tell whether a PR is a breaking change.
    :param labels: Names of the labels of the PR.
    :param body: PR description (Markdown).
    :return: True when the PR has the `breaking-change` label or its description ticks that type.
    """
    return BREAKING_CHANGE_TYPE in labels or BREAKING_CHANGE_TYPE in ticked_types(body)


def add_merged_pull_requests(document: str, pull_requests: list[dict]) -> tuple[str, list[str]]:
    """
    Add every breaking change of a list of merged PRs to the document.
    :param document: Current content of breaking_change.md (may be empty).
    :param pull_requests: PRs as dicts with `number`, `title`, `body` and `labels` (a list of label names). A PR that is listed already leaves the document unchanged.
    :return: The new document and one message per breaking change that has no migration text.
    """
    problems: list[str] = []
    for pull_request in pull_requests:
        body = pull_request.get("body") or ""
        if not is_breaking_change(pull_request.get("labels", []), body):
            continue
        migration = extract_migration(body)
        if migration is None:
            problems.append(f"#{pull_request['number']} is a breaking change without a '{MIGRATION_HEADING}' text, nothing added.")
            continue
        number = int(pull_request["number"])
        document = add_entry(document, number, format_entry(number, pull_request.get("title") or "", migration))
    return document, problems


def format_entry(number: int, title: str, migration: str) -> str:
    """
    Format one document entry.
    :param number: PR number.
    :param title: PR title.
    :param migration: Migration text from extract_migration().
    """
    single_line_title = " ".join(title.split())
    return f"### #{number} {single_line_title}\n\n{migration.strip()}\n"


def add_entry(document: str, number: int, entry: str) -> str:
    """
    Insert an entry at the top of the "Unreleased" section, creating the section when needed.
    :param document: Current content of breaking_change.md (may be empty).
    :param number: PR number of the entry; a PR that is already listed leaves the document unchanged.
    :param entry: Entry text from format_entry().
    """
    if any(int(found) == number for found in _ENTRY_HEADING.findall(document)):
        return document

    if not document.strip():
        document = DOCUMENT_HEADER

    unreleased = re.search(rf"^{re.escape(UNRELEASED_HEADING)}[ \t]*\n", document, re.MULTILINE)
    if unreleased is not None:
        return document[: unreleased.end()] + "\n" + entry + _blank_line_before_rest(document[unreleased.end() :])

    first_release = _SECTION_HEADING.search(document)
    insert_at = first_release.start() if first_release else len(document)
    head = document[:insert_at].rstrip("\n") + "\n\n"
    return head + UNRELEASED_HEADING + "\n\n" + entry + _blank_line_before_rest(document[insert_at:])


def get_unreleased(document: str) -> Optional[str]:
    """
    Return the entries below the "Unreleased" heading.
    :param document: Content of breaking_change.md.
    :return: The entries, or None when there is no section or it is empty.
    """
    span = _unreleased_span(document)
    if span is None:
        return None
    entries = document[span[0] : span[1]].strip()
    return entries or None


def release_document(document: str, version: str, date: str) -> str:
    """
    Turn the "Unreleased" heading into a release heading. The document stays unchanged without unreleased entries.
    :param document: Current content of breaking_change.md.
    :param version: Release tag, for example v1.1.19.
    :param date: Release date (YYYY-MM-DD).
    """
    if get_unreleased(document) is None:
        return document
    return re.sub(rf"^{re.escape(UNRELEASED_HEADING)}[ \t]*$", f"## {version} ({date})", document, count=1, flags=re.MULTILINE)


def format_release_notes(version: str, entries: str) -> str:
    """
    Format the migration block that is appended to the GitHub release notes.
    :param version: Release tag.
    :param entries: Entries from get_unreleased().
    """
    demoted = re.sub(r"^### ", "#### ", entries, flags=re.MULTILINE)
    return f"## Breaking change migration\n\n{demoted}\n\nAll migration notes: [breaking_change.md](https://github.com/OHF-Voice/linux-voice-assistant/blob/{version}/breaking_change.md)\n"


def main(argv: Optional[list[str]] = None) -> int:
    """
    Command line entry point. The PR data is read from the environment (PR_NUMBER, PR_TITLE, PR_BODY), never from arguments.
    :param argv: Arguments, defaults to sys.argv.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Fail when PR_BODY has no migration text.")
    check_pr = sub.add_parser("check-pr", help="Fail when PR_BODY does not tick exactly one type, or ticks the breaking change type without migration text.")
    check_pr.add_argument("--type-out", type=Path, help="Write the ticked type to this file when the description is fine.")
    read_type = sub.add_parser("read-type", help="Print the type in a file written by check-pr, fail when it is not a known type.")
    read_type.add_argument("file", type=Path)
    merged = sub.add_parser("add-merged", help="Add the breaking changes of merged PRs (JSON list in --prs) to the Unreleased section.")
    merged.add_argument("--file", type=Path, default=Path("breaking_change.md"))
    merged.add_argument("--prs", type=Path, required=True)
    add = sub.add_parser("add", help="Add the PR to the Unreleased section.")
    add.add_argument("--file", type=Path, default=Path("breaking_change.md"))
    release = sub.add_parser("release", help="Close the Unreleased section and write the release notes block.")
    release.add_argument("--file", type=Path, default=Path("breaking_change.md"))
    release.add_argument("--version", required=True)
    release.add_argument("--date", required=True)
    release.add_argument("--notes-out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "check":
        if extract_migration(os.environ.get("PR_BODY", "")) is None:
            print(f"Breaking changes need a filled '{MIGRATION_HEADING}' section in the PR description.", file=sys.stderr)
            return 1
        return 0

    if args.command == "check-pr":
        problems = check_pull_request(os.environ.get("PR_BODY", ""))
        for problem in problems:
            print(problem, file=sys.stderr)
        if not problems and args.type_out is not None:
            args.type_out.write_text(ticked_types(os.environ.get("PR_BODY", ""))[0], encoding="utf-8")
        return 1 if problems else 0

    if args.command == "read-type":
        name = args.file.read_text(encoding="utf-8").strip()
        if name not in PR_TYPES:
            print(f"'{name}' is not a known type.", file=sys.stderr)
            return 1
        print(name)
        return 0

    document = args.file.read_text(encoding="utf-8") if args.file.exists() else ""

    if args.command == "add-merged":
        new_document, problems = add_merged_pull_requests(document, json.loads(args.prs.read_text(encoding="utf-8")))
        for problem in problems:
            print(f"::warning::{problem}", file=sys.stderr)
        if new_document != document:
            args.file.write_text(new_document, encoding="utf-8")
        return 0

    if args.command == "add":
        migration = extract_migration(os.environ.get("PR_BODY", ""))
        if migration is None:
            print(f"No '{MIGRATION_HEADING}' text in PR, nothing added.", file=sys.stderr)
            return 1
        entry = format_entry(int(os.environ["PR_NUMBER"]), os.environ.get("PR_TITLE", ""), migration)
        args.file.write_text(add_entry(document, int(os.environ["PR_NUMBER"]), entry), encoding="utf-8")
        return 0

    entries = get_unreleased(document)
    if entries is None:
        print("No unreleased breaking changes.", file=sys.stderr)
        return 0
    args.notes_out.write_text(format_release_notes(args.version, entries), encoding="utf-8")
    args.file.write_text(release_document(document, args.version, args.date), encoding="utf-8")
    return 0


def _unreleased_span(document: str) -> Optional[tuple[int, int]]:
    start = re.search(rf"^{re.escape(UNRELEASED_HEADING)}[ \t]*\n", document, re.MULTILINE)
    if start is None:
        return None
    next_heading = _SECTION_HEADING.search(document, start.end())
    return start.end(), next_heading.start() if next_heading else len(document)


def _join_list_item_lines(body: str) -> str:
    """
    Join the indented continuation lines of Markdown list items onto the line where the item starts.
    :param body: PR description (Markdown).
    :return: The description with every list item on one line, as GitHub renders a wrapped item.
    """
    lines: list[str] = []
    in_item = False
    for line in body.replace("\r\n", "\n").split("\n"):
        if in_item and line[:1] in (" ", "\t") and line.strip() and not _LIST_ITEM_START.match(line):
            lines[-1] = f"{lines[-1].rstrip()} {line.strip()}"
            continue
        lines.append(line)
        in_item = bool(_LIST_ITEM_START.match(line))
    return "\n".join(lines)


def _blank_line_before_rest(rest: str) -> str:
    return "\n" + rest.lstrip("\n") if rest.strip() else ""


if __name__ == "__main__":
    sys.exit(main())

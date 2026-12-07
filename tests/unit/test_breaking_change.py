"""Unit tests for .github/scripts/breaking_change.py (breaking_change.md maintenance)."""

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).parents[2] / ".github" / "scripts" / "breaking_change.py"
_spec = importlib.util.spec_from_file_location("breaking_change", _SCRIPT)
assert _spec is not None and _spec.loader is not None
breaking_change = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(breaking_change)

BODY = """# What does this implement/fix?

Something.

## Breaking change migration

<!-- Only for breaking changes. -->

Rename `FOO` to `BAR` in your `.env`.

## Behavior changes

- none
"""


def test_extract_migration_returns_section_text():
    assert breaking_change.extract_migration(BODY) == "Rename `FOO` to `BAR` in your `.env`."


def test_extract_migration_none_when_only_comment():
    body = "## Breaking change migration\n\n<!-- hint -->\n\n## Checklist\n"
    assert breaking_change.extract_migration(body) is None


def test_extract_migration_none_when_section_missing():
    assert breaking_change.extract_migration("## Behavior changes\n\ntext\n") is None


def test_extract_migration_runs_to_end_and_handles_crlf():
    body = "## Breaking change migration\r\n\r\nDo this.\r\nThen that.\r\n"
    assert breaking_change.extract_migration(body) == "Do this.\nThen that."


def test_format_entry_flattens_title_to_one_line():
    entry = breaking_change.format_entry(12, "Rename\nthe  option", "Do this.")
    assert entry == "### #12 Rename the option\n\nDo this.\n"


def test_add_entry_creates_document_with_unreleased_section():
    entry = breaking_change.format_entry(1, "First", "Text one.")
    result = breaking_change.add_entry("", 1, entry)
    assert result.startswith("# Breaking changes")
    assert "## Unreleased\n\n### #1 First\n\nText one.\n" in result


def test_add_entry_puts_newest_first_in_unreleased():
    document = breaking_change.add_entry("", 1, breaking_change.format_entry(1, "First", "One."))
    document = breaking_change.add_entry(document, 2, breaking_change.format_entry(2, "Second", "Two."))
    assert document.index("### #2 ") < document.index("### #1 ")
    assert document.count("## Unreleased") == 1


def test_add_entry_is_idempotent_per_pr_number():
    document = breaking_change.add_entry("", 1, breaking_change.format_entry(1, "First", "One."))
    assert breaking_change.add_entry(document, 1, breaking_change.format_entry(1, "First", "One.")) == document


def test_add_entry_creates_unreleased_above_existing_release():
    released = "# Breaking changes\n\nIntro.\n\n## v1.0.0 (2026-01-01)\n\n### #5 Old\n\nOld text.\n"
    result = breaking_change.add_entry(released, 6, breaking_change.format_entry(6, "New", "New text."))
    assert result.index("## Unreleased") < result.index("### #6 ") < result.index("## v1.0.0")
    assert "### #5 Old" in result


def test_get_unreleased_returns_only_unreleased_entries():
    document = "# T\n\n## Unreleased\n\n### #2 B\n\nTwo.\n\n## v1.0.0 (2026-01-01)\n\n### #1 A\n\nOne.\n"
    assert breaking_change.get_unreleased(document) == "### #2 B\n\nTwo."


def test_get_unreleased_none_without_section_or_entries():
    assert breaking_change.get_unreleased("# T\n\n## v1.0.0 (2026-01-01)\n") is None
    assert breaking_change.get_unreleased("# T\n\n## Unreleased\n\n## v1.0.0 (2026-01-01)\n") is None


def test_release_document_renames_unreleased_heading():
    document = "# T\n\n## Unreleased\n\n### #2 B\n\nTwo.\n\n## v1.0.0 (2026-01-01)\n"
    result = breaking_change.release_document(document, "v1.1.0", "2026-02-02")
    assert "## v1.1.0 (2026-02-02)" in result
    assert "## Unreleased" not in result


def test_release_document_unchanged_without_unreleased_entries():
    document = "# T\n\n## v1.0.0 (2026-01-01)\n\n### #1 A\n\nOne.\n"
    assert breaking_change.release_document(document, "v1.1.0", "2026-02-02") == document


def test_format_release_notes_demotes_headings_and_links_file():
    notes = breaking_change.format_release_notes("v1.1.0", "### #2 B\n\nTwo.")
    assert notes.startswith("## Breaking change migration\n\n#### #2 B\n\nTwo.")
    assert "blob/v1.1.0/breaking_change.md" in notes


def test_main_check_fails_without_migration(monkeypatch):
    monkeypatch.setenv("PR_BODY", "## Breaking change migration\n\n<!-- x -->\n")
    assert breaking_change.main(["check"]) == 1


def test_main_check_passes_with_migration(monkeypatch):
    monkeypatch.setenv("PR_BODY", BODY)
    assert breaking_change.main(["check"]) == 0


def test_main_add_writes_file(monkeypatch, tmp_path):
    target = tmp_path / "breaking_change.md"
    monkeypatch.setenv("PR_BODY", BODY)
    monkeypatch.setenv("PR_NUMBER", "42")
    monkeypatch.setenv("PR_TITLE", "Rename FOO")
    assert breaking_change.main(["add", "--file", str(target)]) == 0
    assert "### #42 Rename FOO" in target.read_text(encoding="utf-8")


def test_main_add_fails_without_migration_and_writes_nothing(monkeypatch, tmp_path):
    target = tmp_path / "breaking_change.md"
    monkeypatch.setenv("PR_BODY", "no section")
    monkeypatch.setenv("PR_NUMBER", "42")
    assert breaking_change.main(["add", "--file", str(target)]) == 1
    assert not target.exists()


def test_main_release_writes_notes_and_closes_section(tmp_path):
    target = tmp_path / "breaking_change.md"
    notes = tmp_path / "notes.md"
    target.write_text("# T\n\n## Unreleased\n\n### #2 B\n\nTwo.\n", encoding="utf-8")
    args = ["release", "--file", str(target), "--version", "v1.1.0", "--date", "2026-02-02", "--notes-out", str(notes)]
    assert breaking_change.main(args) == 0
    assert "## v1.1.0 (2026-02-02)" in target.read_text(encoding="utf-8")
    assert "#### #2 B" in notes.read_text(encoding="utf-8")


def test_main_release_without_entries_writes_no_notes(tmp_path):
    target = tmp_path / "breaking_change.md"
    notes = tmp_path / "notes.md"
    args = ["release", "--file", str(target), "--version", "v1.1.0", "--date", "2026-02-02", "--notes-out", str(notes)]
    assert breaking_change.main(args) == 0
    assert not notes.exists()


def test_main_requires_command():
    with pytest.raises(SystemExit):
        breaking_change.main([])


TYPES_BODY = "## Types of changes\n\n- [ ] Bugfix — `bugfix`\n- [x] Breaking change — `breaking-change`\n- [ ] Refactor — `refactor`\n"


def test_ticked_types_returns_only_ticked_known_types():
    body = "- [x] Bugfix — `bugfix`\n- [X] Docs — `documentation`\n- [ ] CI — `ci`\n- [x] Other — `unknown`\n- [x] Bugfix again — `bugfix`\n"
    assert breaking_change.ticked_types(body) == ["bugfix", "documentation"]


def test_ticked_types_reads_wrapped_checkbox_lines():
    body = (
        "- [ ] Bugfix (non-breaking change which fixes an issue) — `bugfix`\n"
        "- [x] New feature (non-breaking change which adds functionality) —\n"
        "      `new-feature`\n"
        "- [ ] Breaking change (fix or feature that would cause existing\n"
        "      functionality to not work as expected) — `breaking-change`\n"
    )
    assert breaking_change.ticked_types(body) == ["new-feature"]
    assert breaking_change.check_pull_request(body) == []


def test_ticked_types_reads_checkbox_wrapped_over_several_lines_with_crlf():
    body = "- [x] Breaking change (fix or feature that would cause\r\n  existing functionality to not work\r\n  as expected) — `breaking-change`\r\n"
    assert breaking_change.ticked_types(body) == ["breaking-change"]


def test_ticked_types_keeps_following_items_separate():
    body = "- [x] Bugfix —\n  `bugfix`\n- [x] Docs — `documentation`\n"
    assert breaking_change.ticked_types(body) == ["bugfix", "documentation"]


def test_ticked_types_does_not_join_across_blank_line():
    assert not breaking_change.ticked_types("- [x] New feature —\n\n  `new-feature`\n")


def test_check_pull_request_fails_without_ticked_type():
    problems = breaking_change.check_pull_request("- [ ] Bugfix — `bugfix`\n")
    assert len(problems) == 1 and "No 'Types of changes'" in problems[0]


def test_check_pull_request_fails_with_several_ticked_types():
    problems = breaking_change.check_pull_request("- [x] a — `bugfix`\n- [x] b — `ci`\n")
    assert len(problems) == 1 and "bugfix, ci" in problems[0]


def test_check_pull_request_passes_with_one_type():
    assert breaking_change.check_pull_request("- [x] Bugfix — `bugfix`\n") == []


def test_check_pull_request_breaking_change_needs_migration():
    assert len(breaking_change.check_pull_request(TYPES_BODY)) == 1
    assert breaking_change.check_pull_request(TYPES_BODY + BODY) == []


def test_is_breaking_change_by_label_or_ticked_type():
    assert breaking_change.is_breaking_change(["breaking-change"], "")
    assert breaking_change.is_breaking_change([], TYPES_BODY)
    assert not breaking_change.is_breaking_change(["bugfix"], "- [x] Bugfix — `bugfix`\n")


def test_add_merged_pull_requests_adds_breaking_changes_only():
    pull_requests = [
        {"number": 1, "title": "Plain fix", "body": "- [x] Bugfix — `bugfix`\n", "labels": ["bugfix"]},
        {"number": 2, "title": "Rename FOO", "body": BODY, "labels": ["breaking-change"]},
        {"number": 3, "title": "Rename BAZ", "body": None, "labels": []},
    ]
    document, problems = breaking_change.add_merged_pull_requests("", pull_requests)
    assert "### #2 Rename FOO" in document
    assert "#1" not in document and "#3" not in document
    assert problems == []


def test_add_merged_pull_requests_reports_missing_migration():
    document, problems = breaking_change.add_merged_pull_requests("", [{"number": 5, "title": "x", "body": "", "labels": ["breaking-change"]}])
    assert document == ""
    assert problems == ["#5 is a breaking change without a 'Breaking change migration' text, nothing added."]


def test_add_merged_pull_requests_is_idempotent():
    pull_requests = [{"number": 2, "title": "Rename FOO", "body": BODY, "labels": ["breaking-change"]}]
    once, _ = breaking_change.add_merged_pull_requests("", pull_requests)
    twice, _ = breaking_change.add_merged_pull_requests(once, pull_requests)
    assert once == twice


def test_main_check_pr(monkeypatch):
    monkeypatch.setenv("PR_BODY", "- [x] Bugfix — `bugfix`\n")
    assert breaking_change.main(["check-pr"]) == 0
    monkeypatch.setenv("PR_BODY", "nothing ticked")
    assert breaking_change.main(["check-pr"]) == 1


def test_main_add_merged_writes_file(tmp_path):
    target = tmp_path / "breaking_change.md"
    prs = tmp_path / "prs.json"
    prs.write_text(json.dumps([{"number": 2, "title": "Rename FOO", "body": BODY, "labels": ["breaking-change"]}]), encoding="utf-8")
    assert breaking_change.main(["add-merged", "--file", str(target), "--prs", str(prs)]) == 0
    assert "### #2 Rename FOO" in target.read_text(encoding="utf-8")


def test_main_add_merged_without_breaking_changes_writes_nothing(tmp_path):
    target = tmp_path / "breaking_change.md"
    prs = tmp_path / "prs.json"
    prs.write_text("[]", encoding="utf-8")
    assert breaking_change.main(["add-merged", "--file", str(target), "--prs", str(prs)]) == 0
    assert not target.exists()


def test_main_check_pr_writes_the_ticked_type(monkeypatch, tmp_path):
    target = tmp_path / "type"
    monkeypatch.setenv("PR_BODY", "- [x] Bugfix — `bugfix`\n")
    assert breaking_change.main(["check-pr", "--type-out", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == "bugfix"


def test_main_check_pr_writes_no_type_when_the_description_is_wrong(monkeypatch, tmp_path):
    target = tmp_path / "type"
    monkeypatch.setenv("PR_BODY", "nothing ticked")
    assert breaking_change.main(["check-pr", "--type-out", str(target)]) == 1
    assert not target.exists()


def test_main_read_type_accepts_known_types_only(tmp_path, capsys):
    target = tmp_path / "type"
    target.write_text("ci\n", encoding="utf-8")
    assert breaking_change.main(["read-type", str(target)]) == 0
    assert capsys.readouterr().out.strip() == "ci"
    target.write_text("evil-label", encoding="utf-8")
    assert breaking_change.main(["read-type", str(target)]) == 1

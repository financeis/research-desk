""".env.example: every ``KEY=value`` line is plain, with no comment after the value.

The file is copied into ``.env`` (docs/operations.md). python-dotenv and Docker Compose leave out a
`` # comment`` after an unquoted value, but ``docker run --env-file`` keeps it as part of the value
(``PHASE2_PER_REPORT_TIMEOUT_S=180   # …`` would be read as that whole text, and the number setting
would fail). So a comment goes on its own ``#`` line above. Commented-out examples (``# KEY=value``)
are held to the same rule: they are what a person uncomments.
"""
from __future__ import annotations

import re
from pathlib import Path

import research_desk

ENV_EXAMPLE = Path(research_desk.__file__).resolve().parent.parent / '.env.example'
SETTING_LINE = re.compile(r'^(?P<commented>#\s?)?(?P<name>[A-Z][A-Z0-9_]*)=(?P<value>.*)$')


def setting_lines(text: str) -> list[tuple[int, bool, str, str]]:
    """(line number, commented out, name, value) of every ``KEY=value`` line."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        match = SETTING_LINE.match(line)
        if match:
            found.append((number, bool(match['commented']), match['name'], match['value']))
    return found


def test_no_setting_line_carries_a_comment_after_its_value():
    lines = setting_lines(ENV_EXAMPLE.read_text(encoding='utf-8'))
    assert any(not commented for _, commented, _, _ in lines)
    assert any(commented for _, commented, _, _ in lines)
    with_comment = [f'{number}: {name}' for number, _, name, value in lines if re.search(r'\s#', value)]
    assert with_comment == [], f'.env.example: move these comments onto their own # line above: {with_comment}'


def test_the_rule_reads_plain_commented_and_trailing_comment_lines():
    text = ('# === section ===\n'
            'PLAIN=1\n'
            'WITH_COMMENT=180   # seconds\n'
            '# EXAMPLE=2   # an example to uncomment\n'
            '#  - prose: NOT_A_SETTING=x # prose\n'
            'URL=https://example.com/a#anchor\n')
    lines = setting_lines(text)
    assert [(name, commented) for _, commented, name, _ in lines] == [
        ('PLAIN', False), ('WITH_COMMENT', False), ('EXAMPLE', True), ('URL', False)]
    assert [name for _, _, name, value in lines if re.search(r'\s#', value)] == ['WITH_COMMENT', 'EXAMPLE']

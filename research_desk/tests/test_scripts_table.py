"""docs/contracts.md's scripts table: one row per ``scripts/*.ps1``, naming every parameter.

A script is read the way PowerShell reads it: the comment block ``<# … #>`` left out, the names
of its ``param(…)`` block. Each must appear as ``-Name`` in that script's row, and the row must
give exit codes. A new script, or a new parameter, without its row fails here.
"""
from __future__ import annotations

import re
from pathlib import Path

import research_desk

REPOSITORY = Path(research_desk.__file__).resolve().parent.parent
CONTRACTS = REPOSITORY / 'docs' / 'contracts.md'


def parameters(script: Path) -> list[str]:
    code = re.sub(r'<#.*?#>', '', script.read_text(encoding='utf-8-sig'), flags=re.S)
    block = re.search(r'^param\s*\((.*?)^\)', code, flags=re.S | re.M)
    return re.findall(r'\$(\w+)', block.group(1)) if block else []


def rows() -> dict[str, str]:
    text = CONTRACTS.read_text(encoding='utf-8')
    section = text.split('## 스크립트 — `scripts/*.ps1`', 1)[1].split('\n## ', 1)[0]
    found = {}
    for line in section.splitlines():
        row = re.match(r'\| `(?P<name>[\w.-]+\.ps1)` \|(?P<rest>.*)\|\s*$', line)
        if row:
            assert row['name'] not in found, f'two rows for {row["name"]}'
            found[row['name']] = row['rest']
    return found


def test_every_script_has_a_row_naming_its_parameters_and_exit_codes():
    table = rows()
    scripts = sorted((REPOSITORY / 'scripts').glob('*.ps1'))
    assert sorted(table) == [script.name for script in scripts]
    for script in scripts:
        row = table[script.name]
        for name in parameters(script):
            assert re.search(rf'`-{name}\b', row), f'{script.name}: -{name} is not in its row'
        assert re.search(r'\b0\b', row) and re.search(r'\b1\b', row), f'{script.name}: no exit codes'

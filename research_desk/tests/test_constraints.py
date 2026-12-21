"""constraints.txt: the pinned versions every install uses (this PC, the web server image).

- Every package named in requirements.txt, requirements-workspace.txt and requirements-dev.txt is
  pinned (``name==version``), and the pin is inside the requirement's own range.
- Every package those files pull in, as installed where the tests run, is pinned at exactly the
  installed version, and nothing else is pinned: the file is the set the tests passed with
  (refresh: docs/operations.md, "고정 버전 파일(constraints.txt) 새로 만들기"). A pin whose marker
  does not hold here (``colorama`` off Windows) is left out of both checks.
- Nothing but plain PyPI pins: no ``-e``, no path or URL, no option line.
- The Dockerfile installs with it, and .dockerignore lets it into the build.

``packaging`` reads the requirements: it is installed wherever these tests run (pytest needs it).
"""
from __future__ import annotations

import re
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

import research_desk

REPOSITORY = Path(research_desk.__file__).resolve().parent.parent
CONSTRAINTS = REPOSITORY / 'constraints.txt'
REQUIREMENT_FILES = ('requirements.txt', 'requirements-workspace.txt', 'requirements-dev.txt')


def _lines(path: Path) -> list[str]:
    """The lines of a requirements file without comments (``#`` at the start or after a space)."""
    lines = []
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = re.sub(r'(^|\s)#.*$', '', raw).strip()
        if line:
            lines.append(line)
    return lines


def requirements(name: str) -> list[Requirement]:
    """The requirements of one file, its ``-r`` files followed."""
    found = []
    for line in _lines(REPOSITORY / name):
        if line.startswith('-r '):
            found += requirements(line[3:].strip())
        else:
            found.append(Requirement(line))
    return found


def pins() -> dict[str, Requirement]:
    pinned = {}
    for line in _lines(CONSTRAINTS):
        assert not line.startswith('-'), f'not a plain pin: {line}'
        pin = Requirement(line)
        assert pin.url is None and not pin.extras, f'not a plain PyPI pin: {line}'
        [spec] = list(pin.specifier)
        assert spec.operator == '==' and re.fullmatch(r'[0-9][0-9A-Za-z.]*', spec.version), line
        name = canonicalize_name(pin.name)
        assert name not in pinned, f'pinned twice: {pin.name}'
        pinned[name] = pin
    return pinned


def pinned_version(pin: Requirement) -> str:
    return next(iter(pin.specifier)).version


def pulled_in(roots: list[Requirement]) -> set[str]:
    """Every package ``roots`` pull in here (markers and extras as pip reads them), by name."""
    seen: set[tuple[str, frozenset]] = set()
    names: set[str] = set()
    todo = [root for root in roots if root.marker is None or root.marker.evaluate()]
    while todo:
        requirement = todo.pop()
        name = canonicalize_name(requirement.name)
        key = (name, frozenset(requirement.extras))
        if key in seen:
            continue
        seen.add(key)
        names.add(name)
        try:
            dependencies = metadata.requires(requirement.name) or []
        except metadata.PackageNotFoundError:
            continue    # reported as not installed by the test below
        for text in dependencies:
            dependency = Requirement(text)
            extras = requirement.extras or {''}
            if dependency.marker is None or any(dependency.marker.evaluate({'extra': extra}) for extra in extras):
                todo.append(dependency)
    return names


def test_every_package_the_requirement_files_name_is_pinned_inside_its_range():
    pinned = pins()
    for name in REQUIREMENT_FILES:
        for requirement in requirements(name):
            key = canonicalize_name(requirement.name)
            assert key in pinned, f'{requirement.name} ({name}) has no pin in constraints.txt'
            version = pinned_version(pinned[key])
            assert requirement.specifier.contains(version, prereleases=True), (
                f'{requirement.name}=={version} in constraints.txt is outside {requirement} ({name})')


def test_the_pins_are_what_the_tests_run_with_and_nothing_more():
    pinned = {name: pin for name, pin in pins().items() if pin.marker is None or pin.marker.evaluate()}
    needed = pulled_in(requirements('requirements-dev.txt'))
    missing = sorted(needed - set(pinned))
    extra = sorted(set(pinned) - needed)
    stale = []
    for name in sorted(needed & set(pinned)):
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            stale.append(f'{name}: not installed here')
            continue
        if installed != pinned_version(pinned[name]):
            stale.append(f'{name}: pinned {pinned_version(pinned[name])}, installed {installed}')
    assert (missing, extra, stale) == ([], [], []), (
        'constraints.txt is not the tested set: refresh it (docs/operations.md). '
        f'missing {missing}, not pulled in {extra}, other version {stale}')


def test_the_web_server_image_installs_with_the_pins():
    dockerfile = (REPOSITORY / 'Dockerfile').read_text(encoding='utf-8')
    copied = re.search(r'^COPY (?P<files>[^\n]*requirements-workspace\.txt[^\n]*) \./$', dockerfile, re.M)
    assert copied and 'constraints.txt' in copied['files'].split()
    installs = re.findall(r'^RUN pip install (?P<args>[^\n]*)$', dockerfile, re.M)
    assert installs == ['-r requirements-workspace.txt -c constraints.txt']
    ignored = (REPOSITORY / '.dockerignore').read_text(encoding='utf-8').splitlines()
    assert '!constraints.txt' in ignored
    assert CONSTRAINTS.read_bytes().isascii()     # pip reads it in the system code page on old pips

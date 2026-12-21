"""constraints.txt: the pinned versions every install uses (this PC, the web server image).

- Every package named in requirements.txt, requirements-workspace.txt and requirements-dev.txt is
  pinned (``name==version``), and the pin is inside the requirement's own range.
- Every package those files pull in, as installed where the tests run, is pinned at exactly the
  installed version, and nothing else is pinned: the file is the set the tests passed with
  (refresh: docs/operations.md, "고정 버전 파일(constraints.txt) 새로 만들기"). A pin whose marker
  does not hold here (``colorama`` off Windows) is left out of both checks.
- Nothing but plain PyPI pins: no ``-e``, no path or URL, no option line.
- The Dockerfile installs with it (its one pip install), and .dockerignore lets it into the build.
- What the image installs is pinned there too: its requirement file walked with the markers of its
  platform (Linux, the Python of the base image's ``python:3.x-…`` tag), not this PC's.

``packaging`` reads the requirements: it is installed wherever these tests run (pytest needs it).
"""
from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path
from typing import Optional

import pytest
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


def pulled_in(roots: list[Requirement], environment: Optional[dict] = None,
              not_installed: Optional[set[str]] = None) -> set[str]:
    """Every package ``roots`` pull in (markers and extras as pip reads them), by name: here, or
    with the markers of ``environment`` (another platform; see ``image_environments``).

    The dependencies of each package come from its metadata installed here. A package that is not
    installed here (one pulled in only elsewhere) is counted, but what it pulls in cannot be known
    without installing it: its name goes into ``not_installed`` when that set is given."""
    def holds(marker, extra: str = '') -> bool:
        if marker is None:
            return True
        return marker.evaluate({'extra': extra} if environment is None else {**environment, 'extra': extra})

    seen: set[tuple[str, frozenset]] = set()
    names: set[str] = set()
    todo = [root for root in roots if holds(root.marker)]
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
            if not_installed is not None:
                not_installed.add(name)
            continue    # here: reported as not installed by the test below
        for text in dependencies:
            dependency = Requirement(text)
            extras = requirement.extras or {''}
            if any(holds(dependency.marker, extra) for extra in extras):
                todo.append(dependency)
    return names


# ── the web server image's platform ──────────────────────────────────────────

def _dockerfile() -> str:
    return (REPOSITORY / 'Dockerfile').read_text(encoding='utf-8')


def image_python_version() -> str:
    """``3.11`` from the image's last ``FROM python:3.11-…`` line (the stage that installs)."""
    stages = re.findall(r'^FROM (\S+)', _dockerfile(), re.M)
    assert stages, 'no FROM line in the Dockerfile'
    tag = re.fullmatch(r'python:(?P<version>3\.\d+)(?:[.-]\S*)?', stages[-1])
    assert tag, f'the image is not built FROM python:<3.x>-…: {stages[-1]} (teach this test about it)'
    return tag['version']


def image_requirement_file() -> str:
    [line] = re.findall(r'^RUN pip install (?P<args>[^\n]*)$', _dockerfile(), re.M)
    files = re.findall(r'-r (\S+)', line)
    assert len(files) == 1, line
    return files[0]


def image_environments(python: str) -> list[dict]:
    """The marker values pip sees in the image: Linux, CPython ``python`` (any patch release of the
    floating tag, on either machine Docker Desktop builds for). Every key is set, so nothing of
    this PC leaks in."""
    found = []
    for machine in ('x86_64', 'aarch64'):
        for patch in ('0', '99'):
            found.append({'os_name': 'posix', 'sys_platform': 'linux', 'platform_system': 'Linux',
                          'platform_machine': machine, 'platform_release': '', 'platform_version': '',
                          'platform_python_implementation': 'CPython', 'implementation_name': 'cpython',
                          'implementation_version': f'{python}.{patch}', 'python_version': python,
                          'python_full_version': f'{python}.{patch}'})
    return found


def image_gaps(roots: list[Requirement], pinned: dict[str, Requirement],
               environments: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """For what ``roots`` pull in under any of ``environments``: (not pinned, pinned by a pin whose
    marker does not hold in every one of them, not installed here — their dependencies unseen)."""
    needed: set[str] = set()
    only_there: set[str] = set()
    for environment in environments:
        needed |= pulled_in(roots, environment, only_there)
    unpinned = sorted(needed - set(pinned))
    pin_off_there = sorted(name for name in needed & set(pinned) if pinned[name].marker is not None
                           and not all(pinned[name].marker.evaluate(env) for env in environments))
    return unpinned, pin_off_there, sorted(only_there)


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
    assert len(re.findall(r'\bpip\b[^\n]*\binstall\b', dockerfile)) == 1   # no other install, joined or not
    ignored = (REPOSITORY / '.dockerignore').read_text(encoding='utf-8').splitlines()
    assert '!constraints.txt' in ignored
    assert CONSTRAINTS.read_bytes().isascii()     # pip reads it in the system code page on old pips


def test_everything_the_web_server_image_installs_is_pinned_there():
    """The other tests read markers as they hold on this PC (Windows); the image is Linux with the
    Python of its base image tag. Walk the image's requirement file with the image's markers: every
    package pip would install there must be pinned, by a pin whose own marker holds there.

    What this cannot see: the dependencies of a package that only the image installs (it is not
    installed here, so its metadata is not here). Such a package itself must still be pinned; its
    own dependencies are only checked when the image is built (pip then installs them unpinned)."""
    python = image_python_version()
    unpinned, pin_off_there, only_there = image_gaps(requirements(image_requirement_file()), pins(),
                                                     image_environments(python))
    assert (unpinned, pin_off_there) == ([], []), (
        f'the image (Linux, Python {python}) would install without a pin: {unpinned}; with a pin whose '
        f'marker does not hold there: {pin_off_there}. Add them to constraints.txt (docs/operations.md). '
        f'Not installed on this PC, so their own dependencies were not looked at: {only_there}')


def test_the_image_check_finds_what_only_the_image_would_install():
    """A package only Linux pulls in, unpinned, and a pin whose marker leaves it out on Linux: both
    invisible to the checks that read this PC's markers, both found with the image's."""
    roots = [Requirement('uvloop>=0.19; sys_platform == "linux"'),
             Requirement('colorama>=0.4; platform_system == "Linux"')]
    pinned = {'colorama': Requirement('colorama==0.4.6 ; platform_system == "Windows"')}
    unpinned, pin_off_there, _ = image_gaps(roots, pinned, image_environments('3.11'))
    assert (unpinned, pin_off_there) == (['uvloop'], ['colorama'])
    if sys.platform == 'win32':
        assert pulled_in(roots) == set()   # what the other tests see here


def test_the_image_platform_is_read_from_the_dockerfile(monkeypatch, tmp_path):
    assert image_python_version() == '3.11' and image_requirement_file() == 'requirements-workspace.txt'
    (tmp_path / 'Dockerfile').write_text(
        'FROM node:22-bookworm-slim AS screen\nFROM python:3.13-slim-trixie\n'
        'RUN pip install -r requirements-other.txt -c constraints.txt\n', encoding='utf-8')
    monkeypatch.setattr(sys.modules[__name__], 'REPOSITORY', tmp_path)
    assert image_python_version() == '3.13' and image_requirement_file() == 'requirements-other.txt'
    environments = image_environments('3.13')
    assert {env['python_version'] for env in environments} == {'3.13'}
    assert {(env['sys_platform'], env['platform_system'], env['os_name']) for env in environments} == {
        ('linux', 'Linux', 'posix')}
    (tmp_path / 'Dockerfile').write_text('FROM debian:bookworm\n', encoding='utf-8')
    with pytest.raises(AssertionError, match='teach this test'):
        image_python_version()

"""One release identity everywhere: label, Python package, PWA package and README."""

import json
import re
import tomllib

import alodbe
from alodbe.config import REPO_ROOT


def test_release_label_matches_every_package_version():
    major, minor, patch = re.fullmatch(r"V(\d+)\.(\d+)\.(\d{3})", alodbe.RELEASE_LABEL).groups()
    expected = f"{int(major)}.{int(minor)}.{int(patch)}"
    assert alodbe.__version__ == expected
    pyproject = tomllib.loads((REPO_ROOT / "backend" / "pyproject.toml").read_text("utf-8"))
    assert pyproject["project"]["version"] == expected
    package = json.loads((REPO_ROOT / "frontend" / "package.json").read_text("utf-8"))
    assert package["version"] == expected
    lock = json.loads((REPO_ROOT / "frontend" / "package-lock.json").read_text("utf-8"))
    assert lock["version"] == lock["packages"][""]["version"] == expected
    readme = (REPO_ROOT / "README.md").read_text("utf-8")
    assert f"Durum: {alodbe.RELEASE_LABEL} " in readme

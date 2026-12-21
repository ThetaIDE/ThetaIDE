"""Local Theta viewer links shared by the desktop and headless tools."""
from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from .workspace import WorkspacePaths

SCHEME = "thetaide"
_BASE = f"{SCHEME}://open/v1/"
_FILE_SUFFIXES = {
    "doc": frozenset({".md", ".markdown", ".txt", ".rst", ".yaml", ".yml", ".json", ".toml", ".csv", ".log", ".py"}),
    "figure": frozenset({".yaml"}),
    "report": frozenset({".tex"}),
    "plot": frozenset({".csv", ".png", ".jpg", ".jpeg", ".bmp"}),
}


def _relative(value: str) -> str:
    if (not value or "\\" in value or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise ValueError("Theta links require a relative path.")
    return value


def _file_root(paths: WorkspacePaths, kind: str) -> Path:
    if kind == "doc":
        return paths.root / "docs"
    if kind in {"figure", "report"}:
        return paths.discussion
    return paths.root


@dataclass(frozen=True)
class ViewerLink:
    kind: str
    workspace: str
    path: str
    run: str | None = None

    def __post_init__(self):
        if not self.workspace or any(ord(char) < 32 for char in self.workspace):
            raise ValueError("Theta link has an invalid workspace identifier.")
        _relative(self.path)
        if self.kind == "artifact":
            if not self.run or "/" not in _relative(self.run):
                raise ValueError("A run artifact link requires a group and run ID.")
        elif self.kind not in _FILE_SUFFIXES or self.run is not None:
            raise ValueError("Unknown Theta viewer link target.")

    def url(self) -> str:
        fields = {"workspace": self.workspace, "path": self.path}
        if self.run is not None:
            fields["run"] = self.run
        return f"{_BASE}{self.kind}?{urlencode(fields)}"

    @classmethod
    def parse(cls, value: str) -> ViewerLink:
        if len(value) > 8192 or any(ord(char) <= 32 for char in value) or re.search(r"%(?![0-9a-fA-F]{2})", value):
            raise ValueError("Invalid Theta link.")
        url = urlsplit(value)
        if url.scheme != SCHEME or url.netloc != "open" or url.fragment or not url.path.startswith("/v1/"):
            raise ValueError("Expected a Theta viewer link.")
        fields = parse_qsl(url.query, strict_parsing=True, errors="strict", max_num_fields=3)
        kind = url.path.removeprefix("/v1/")
        params = dict(fields)
        expected = {"workspace", "path", "run"} if kind == "artifact" else {"workspace", "path"}
        if len(fields) != len(expected) or params.keys() != expected:
            raise ValueError("Theta link has invalid parameters.")
        return cls(kind, **params)

    def check_workspace(self, paths: WorkspacePaths) -> None:
        if self.workspace != paths.identity:
            raise ValueError("This link belongs to a different workspace. Open that workspace and try again.")

    def resolve_file(self, paths: WorkspacePaths) -> Path:
        self.check_workspace(paths)
        root = _file_root(paths, self.kind)
        file = (root / self.path).resolve()
        if (not file.is_relative_to(root) or file.suffix.lower() not in _FILE_SUFFIXES[self.kind]
                or not file.is_file()):
            raise ValueError("The linked file is unavailable in this workspace.")
        return file


def file_link(paths: WorkspacePaths, kind: str, path: Path) -> ViewerLink:
    root = _file_root(paths, kind)
    candidate = path.resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("The file is outside the Theta viewer’s workspace folder.")
    link = ViewerLink(kind, paths.identity, candidate.relative_to(root).as_posix())
    link.resolve_file(paths)
    return link


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="theta link", description="Print a local Theta viewer link.")
    parser.add_argument("kind", choices=[*_FILE_SUFFIXES, "artifact"])
    parser.add_argument("path", help="Workspace-relative file path, or the manifest path for a run artifact")
    parser.add_argument("--workspace", type=Path, help="Workspace containing the link target")
    parser.add_argument("--run", help="Group/run ID for a run artifact")
    parser.add_argument("--label", help="Emit a Markdown link with this label")
    args = parser.parse_args(argv)
    try:
        paths = WorkspacePaths.for_process() if args.workspace is None else WorkspacePaths(args.workspace)
        if args.kind == "artifact":
            link = ViewerLink(args.kind, paths.identity, args.path, args.run)
        else:
            if args.run is not None:
                parser.error("--run is only available for run artifacts")
            link = file_link(paths, args.kind, paths.root / args.path)
    except (KeyError, OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    url = link.url()
    if args.label:
        label = re.sub(r"([\\\[\]])", r"\\\1", " ".join(args.label.splitlines()))
        print(f"[{label}]({url})")
    else:
        print(url)
    return 0

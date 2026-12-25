"""LaTeX documents of the Discussion tab: files, templates, figure references, builds and logs. No Qt.

    discussion/<name>.tex                       a document for the whole workspace
    discussion/<group>/<subdirs>/<name>.tex     a document beside a group, folder,
                                                experiment or saved run's figures

Documents compile in a build overlay, ``<state folder>/cache/discussion/``, that mirrors the
discussion tree with symlinks (copies where symlinks are unavailable). Each figure a document
names in ``\\includegraphics`` is exported there as ``<figure>.pdf`` beside its ``.yaml``, so
``\\includegraphics{convergence}`` in ``group/exp/report.tex`` finds ``group/exp/convergence.yaml``
and ``\\includegraphics{../other/final_performance}`` reaches another experiment's figure. Build
products (``.aux``, ``.log``, the PDF) stay in the overlay; the discussion tree holds only sources.

The engine is pdflatex unless the document's first lines carry a TeX magic comment,
``% !TEX program = xelatex`` or ``lualatex``. latexmk runs the engine (and BibTeX/Biber) as often
as needed; without latexmk the engine runs twice.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .model import FigureError, check_figure_name, figure_dir

SUFFIX = ".tex"
ENGINES = {"pdflatex": "-pdf", "xelatex": "-xelatex", "lualatex": "-lualatex"}
DEFAULT_ENGINE = "pdflatex"
EXPORT_KEY_SUFFIX = ".figure-key"
FIGURE_WIDTH = r"\linewidth"


class DocumentError(FigureError):
    """A document name, location or reference Theta cannot use."""


# ── Documents ────────────────────────────────────────────────────────────────


def document_dir(paths, rel: str = "") -> Path:
    """The folder of documents at a tree node; the discussion root for ``""``."""
    return figure_dir(paths, rel) if rel else paths.discussion


def documents(paths, rel: str = "") -> list[Path]:
    """The ``.tex`` documents at a tree node, sorted by name."""
    folder = document_dir(paths, rel)
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix == SUFFIX and not p.name.startswith("."))


def document_folder(paths, path: Path) -> str:
    """The tree node ``rel`` a document belongs to (``""`` at the discussion root)."""
    rel = Path(path).parent.relative_to(paths.discussion).as_posix()
    return "" if rel == "." else rel


def _taken(folder: Path, name: str) -> bool:
    return (folder / f"{name}{SUFFIX}").exists() or (folder / f"{name}.yaml").exists()


def _free_name(folder: Path, base: str) -> str:
    name, index = base, 1
    while _taken(folder, name):
        index += 1
        name = f"{base}_{index}"
    return name


TEMPLATES = {"report": "Report", "presentation": "Presentation"}


def _title(rel: str) -> str:
    return rel.split("/")[-1].replace("_", " ").replace("-", " ").strip().capitalize() if rel else "Results"


def _escape(text: str) -> str:
    return re.sub(r"([#$%&_{}])", r"\\\1", text)


def template_text(template: str, rel: str, figure_names=()) -> str:
    """A starter document; one figure (or slide) per figure already at the node."""
    title = _escape(_title(rel))
    if template == "report":
        figures = "".join(
            "\n\\begin{figure}[htbp]\n  \\centering\n"
            f"  \\includegraphics[width={FIGURE_WIDTH}]{{{name}}}\n"
            f"  \\caption{{{_escape(name.replace('_', ' '))}.}}\n  \\label{{fig:{name}}}\n\\end{{figure}}\n"
            for name in figure_names)
        return (
            "\\documentclass[11pt]{article}\n"
            "\\usepackage[margin=1in]{geometry}\n"
            "\\usepackage{graphicx}\n"
            "\\usepackage{amsmath}\n"
            "\\usepackage{booktabs}\n"
            "\\usepackage[hidelinks]{hyperref}\n\n"
            f"\\title{{{title}}}\n\\author{{}}\n\\date{{\\today}}\n\n"
            "\\begin{document}\n\\maketitle\n\n"
            "\\section{Introduction}\n\n"
            "% A Discussion figure is included by its name, relative to this file:\n"
            "%   \\includegraphics[width=\\linewidth]{convergence}\n"
            "%   \\includegraphics[width=\\linewidth]{../other_experiment/final_performance}\n\n"
            "\\section{Results}\n"
            f"{figures}\n"
            "\\section{Discussion}\n\n"
            "\\end{document}\n")
    if template == "presentation":
        frames = "".join(
            f"\n\\begin{{frame}}{{{_escape(name.replace('_', ' '))}}}\n  \\centering\n"
            f"  \\includegraphics[width=\\linewidth,height=0.8\\textheight,keepaspectratio]{{{name}}}\n"
            "\\end{frame}\n"
            for name in figure_names)
        return (
            "\\documentclass[aspectratio=169]{beamer}\n"
            "\\usetheme{default}\n"
            "\\setbeamertemplate{navigation symbols}{}\n"
            "\\usepackage{graphicx}\n"
            "\\usepackage{booktabs}\n\n"
            f"\\title{{{title}}}\n\\author{{}}\n\\date{{\\today}}\n\n"
            "\\begin{document}\n\n"
            "\\begin{frame}\n  \\titlepage\n\\end{frame}\n\n"
            "% A Discussion figure is included by its name, relative to this file:\n"
            "%   \\includegraphics[width=\\linewidth]{convergence}\n"
            f"{frames}\n"
            "\\begin{frame}{Takeaways}\n  \\begin{itemize}\n    \\item \n  \\end{itemize}\n\\end{frame}\n\n"
            "\\end{document}\n")
    raise DocumentError(f"Unknown document template {template!r}")


def create_document(paths, rel: str, template: str) -> Path:
    """Write ``report.tex`` or ``presentation.tex`` (``_2``, ``_3``… when taken) at a tree node."""
    from .model import figures
    folder = document_dir(paths, rel)
    text = template_text(template, rel, [p.stem for p in figures(paths, rel)] if rel else ())
    path = folder / f"{_free_name(folder, template)}{SUFFIX}"
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def read_document(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def write_document(path: Path, text: str) -> bool:
    """Write the source when it changed, atomically."""
    path = Path(path)
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return True


def rename_document(paths, path: Path, name: str) -> Path:
    """Rename a document; its previous build products are discarded."""
    path = Path(path)
    name = check_figure_name(name)
    if name == path.stem:
        return path
    if _taken(path.parent, name):
        raise DocumentError(f"A figure or document named {name!r} already exists here.")
    target = path.with_name(f"{name}{SUFFIX}")
    path.rename(target)
    discard_build(paths, path)
    return target


def duplicate_document(path: Path) -> Path:
    """Copy a document to ``<name>_copy`` (``_copy_2``… when taken)."""
    path = Path(path)
    target = path.with_name(f"{_free_name(path.parent, f'{path.stem}_copy')}{SUFFIX}")
    target.write_bytes(path.read_bytes())
    return target


def delete_document(paths, path: Path, discard) -> None:
    """Remove a document with ``discard(path)``, and its build."""
    discard(Path(path))
    discard_build(paths, path)


# ── Figure references ────────────────────────────────────────────────────────

_COMMENT = re.compile(r"(?<!\\)%.*$", re.MULTILINE)
_GRAPHICS = re.compile(r"\\includegraphics\*?\s*(?:\[[^\]]*\]\s*)*\{([^}]*)\}")
_INPUTS = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]*)\}")


def strip_comments(source: str) -> str:
    return _COMMENT.sub("", source)


def _inside(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def figure_references(paths, document: Path) -> list[Path]:
    """The Discussion figures a document (and the files it inputs) names in ``\\includegraphics``.

    Names resolve as LaTeX resolves them: relative to the main document's folder, with or without
    ``.pdf``. Each figure is listed once, in order of first use.
    """
    document = Path(document)
    root, base = paths.discussion, document.parent
    found, seen, pending = [], set(), [document]
    visited = set()
    while pending:
        current = pending.pop(0)
        key = current.resolve()
        if key in visited or not current.is_file():
            continue
        visited.add(key)
        try:
            source = strip_comments(current.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            continue
        for match in _GRAPHICS.finditer(source):
            name = match.group(1).strip()
            if not name or "\\" in name or "#" in name:
                continue
            stem = name[:-4] if name.lower().endswith(".pdf") else name
            figure = (base / f"{stem}.yaml")
            if figure.is_file() and _inside(root, figure):
                figure = Path(os.path.normpath(figure))
                if figure not in seen:
                    seen.add(figure)
                    found.append(figure)
        for match in _INPUTS.finditer(source):
            name = match.group(1).strip()
            if name:
                child = base / (name if name.endswith(SUFFIX) else f"{name}{SUFFIX}")
                if _inside(root, child):
                    pending.append(child)
    return found


def relative_reference(document: Path, figure: Path) -> str:
    """The name a document uses for a figure: its path relative to the document, without ``.yaml``."""
    return Path(os.path.relpath(Path(figure).with_suffix(""), Path(document).parent)).as_posix()


# ── The build overlay ────────────────────────────────────────────────────────


def overlay_root(paths) -> Path:
    return paths.state("cache", "discussion")


def overlay_path(paths, source: Path) -> Path:
    """Where a discussion file appears in the build overlay."""
    return overlay_root(paths) / Path(source).relative_to(paths.discussion)


def output_pdf(paths, document: Path) -> Path:
    return overlay_path(paths, document).with_suffix(".pdf")


def log_path(paths, document: Path) -> Path:
    return overlay_path(paths, document).with_suffix(".log")


def export_path(paths, figure: Path) -> Path:
    """The exported PDF of a figure ``.yaml`` in the overlay."""
    return overlay_path(paths, figure).with_suffix(".pdf")


def export_key_path(paths, figure: Path) -> Path:
    target = export_path(paths, figure)
    return target.with_name(f".{target.name}{EXPORT_KEY_SUFFIX}")


def _link(target: Path, link: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:  # no symlink privilege (Windows): copy instead
        shutil.copy2(target, link)


def prepare_overlay(paths) -> Path:
    """Mirror the discussion tree into the overlay; returns the overlay root.

    Each source file appears as a symlink (or a copy). Links whose sources are gone and the
    exports of deleted figures are removed; build products are kept.
    """
    source, build = paths.discussion, overlay_root(paths)
    build.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        for directory, dirnames, filenames in os.walk(source):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            here = Path(directory)
            target_dir = build / here.relative_to(source)
            target_dir.mkdir(parents=True, exist_ok=True)
            for filename in filenames:
                if filename.startswith(".") or filename.endswith(".tmp"):
                    continue
                if filename.lower().endswith(".pdf") and (here / f"{filename[:-4]}.yaml").is_file():
                    continue  # the figure's export takes this name
                original, link = here / filename, target_dir / filename
                if link.is_symlink():
                    if Path(os.readlink(link)) == original:
                        continue
                    link.unlink()
                elif link.exists():
                    if link.stat().st_mtime_ns >= original.stat().st_mtime_ns and \
                            link.stat().st_size == original.stat().st_size:
                        continue  # an unchanged copy
                    link.unlink()
                _link(original, link)
    for directory, _dirnames, filenames in os.walk(build):
        here = Path(directory)
        for filename in filenames:
            path = here / filename
            if path.is_symlink() and not path.exists():
                path.unlink()
            elif filename.endswith(EXPORT_KEY_SUFFIX):
                figure = source / here.relative_to(build) / filename[1:-len(EXPORT_KEY_SUFFIX)]
                figure = figure.with_suffix(".yaml")
                if not figure.is_file():
                    path.unlink()
                    figure_pdf = here / filename[1:-len(EXPORT_KEY_SUFFIX)]
                    if figure_pdf.is_file() and not figure_pdf.is_symlink():
                        figure_pdf.unlink()
    return build


BUILD_SUFFIXES = (".aux", ".log", ".out", ".toc", ".nav", ".snm", ".vrb", ".fls", ".fdb_latexmk", ".synctex.gz",
                  ".bbl", ".blg", ".bcf", ".run.xml", ".lof", ".lot", ".xdv", ".pdf")


def discard_build(paths, document: Path) -> None:
    """Remove a document's build products from the overlay."""
    base = overlay_path(paths, document)
    for suffix in BUILD_SUFFIXES:
        target = base.with_name(base.stem + suffix)
        if target.is_file() and not target.is_symlink():
            target.unlink()


# ── Engines ──────────────────────────────────────────────────────────────────

_PROGRAM = re.compile(r"^\s*%\s*!\s*TeX\s+(?:TS-)?program\s*=\s*(\w+)", re.IGNORECASE)


def tex_program(source: str) -> str:
    """The engine a ``% !TEX program = …`` magic comment in the first lines selects."""
    for line in source.splitlines()[:20]:
        match = _PROGRAM.match(line)
        if match:
            program = match.group(1).lower()
            if program not in ENGINES:
                raise DocumentError(f"Unsupported TeX program {program!r}; use {', '.join(ENGINES)}.")
            return program
    return DEFAULT_ENGINE


def tex_search_path() -> list[str]:
    """PATH plus the usual TeX distribution locations (apps opened from Finder lack the shell's PATH)."""
    directories = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    extra = ["/Library/TeX/texbin", "/opt/homebrew/bin", "/usr/local/bin", "/usr/texbin"]
    for root in (Path("/usr/local/texlive"), Path.home() / "texlive"):
        if root.is_dir():
            for year in sorted(root.iterdir(), reverse=True):
                extra.extend(str(p) for p in sorted((year / "bin").glob("*")) if p.is_dir())
    for directory in extra:
        if directory not in directories:
            directories.append(directory)
    return directories


def find_program(name: str) -> str | None:
    return shutil.which(name, path=os.pathsep.join(tex_search_path()))


@dataclass(frozen=True)
class BuildPlan:
    """The commands that compile a document, run in order in ``cwd``."""

    engine: str
    commands: tuple  # of argv tuples
    cwd: Path
    env_path: str


NO_TEX = ("No LaTeX installation found. Install MacTeX (macOS), TeX Live (Linux) or MiKTeX (Windows), "
          "then Recompile.")


def build_plan(paths, document: Path, source: str) -> BuildPlan:
    """latexmk with the document's engine, or the engine itself twice."""
    engine = tex_program(source)
    cwd = overlay_path(paths, document).parent
    name = Path(document).name
    flags = ("-interaction=nonstopmode", "-file-line-error", "-synctex=1")
    latexmk = find_program("latexmk")
    engine_path = find_program(engine)
    if engine_path is None:
        raise DocumentError(NO_TEX if latexmk is None and find_program(DEFAULT_ENGINE) is None
                            else f"{engine} is not installed.")
    env_path = os.pathsep.join([str(Path(engine_path).parent), *tex_search_path()])
    if latexmk is not None:
        # -g: every compile runs the engine. latexmk records a missing figure without its .pdf
        # extension, so an export that appears after a failed build would not make it rerun.
        commands = ((latexmk, ENGINES[engine], "-g", "-f", *flags, name),)
    else:
        commands = ((engine_path, *flags, name),) * 2
    return BuildPlan(engine, commands, cwd, env_path)


# ── Logs ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LogEntry:
    """One problem from a build: ``level`` is "error" or "warning"; ``file`` is a discussion path or None."""

    level: str
    message: str
    file: Path | None = None
    line: int | None = None


_FILE_LINE = re.compile(r"^(?P<file>(?:\.{0,2}/|[A-Za-z]:[\\/])?[^:\n]*?\.(?:tex|sty|cls|bib|bbl|ltx|dtx)):(?P<line>\d+): (?P<message>.*)$")
_BANG = re.compile(r"^! (?P<message>.*)$")
_LINE_REF = re.compile(r"^l\.(?P<line>\d+)")
_WARNING = re.compile(r"^(?P<message>(?:LaTeX|Package [\w-]+|Class [\w-]+|pdfTeX) warning:?.*)$", re.IGNORECASE)
_CONTINUATION = re.compile(r"^\([\w-]+\)\s+(\S.*)$")
_INPUT_LINE = re.compile(r"on input line (\d+)\.?$")


def _source_file(paths, cwd: Path, name: str) -> Path | None:
    """Map a log's file name (relative to the build folder, or in the overlay) to the discussion tree."""
    candidate = Path(name)
    if not candidate.is_absolute():
        candidate = cwd / candidate
    candidate = Path(os.path.normpath(candidate))
    root = overlay_root(paths)
    try:
        return paths.discussion / candidate.relative_to(root)
    except ValueError:
        return None


def parse_log(paths, document: Path, text: str) -> list[LogEntry]:
    """Errors and warnings of a ``-file-line-error`` log, mapped back to discussion files.

    A warning without a file belongs to the document; package files outside the tree have
    no file. Repeated messages from later passes appear once.
    """
    document = Path(document)
    cwd = overlay_path(paths, document).parent
    lines = text.splitlines()
    entries, seen = [], set()

    def add(entry):
        key = (entry.level, entry.message, entry.file, entry.line)
        if key not in seen:
            seen.add(key)
            entries.append(entry)

    index = 0
    while index < len(lines):
        line = lines[index]
        match = _FILE_LINE.match(line)
        if match:
            add(LogEntry("error", match.group("message").strip(), _source_file(paths, cwd, match.group("file")),
                         int(match.group("line"))))
            index += 1
            continue
        match = _BANG.match(line)
        if match:
            number = None
            for follow in lines[index + 1:index + 12]:
                found = _LINE_REF.match(follow)
                if found:
                    number = int(found.group("line"))
                    break
            add(LogEntry("error", match.group("message").strip(), document if number else None, number))
            index += 1
            continue
        match = _WARNING.match(line)
        if match:
            message = match.group("message").strip()
            # Package warnings continue on lines that start with "(<package>)".
            while index + 1 < len(lines) and _CONTINUATION.match(lines[index + 1]):
                index += 1
                message += " " + _CONTINUATION.match(lines[index]).group(1).strip()
            number = _INPUT_LINE.search(message)
            add(LogEntry("warning", message, document if number else None, int(number.group(1)) if number else None))
        index += 1
    return entries

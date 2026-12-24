"""The papers components are tied to: their manifests' ``references``. Headless.

A manifest lists each paper once, with its ``title``, ``authors``, ``venue`` and ``year``, and its
``doi``, ``abstract``, and the ``url`` and ``pdf`` where it can be read. ``capabilities`` names the capabilities a paper describes;
without it the paper describes the whole package. See docs/reference/REFERENCES.md.
"""

from __future__ import annotations

import copy
import json
import os
import re
import unicodedata

REFERENCE_SCHEMA = {
    "type": "object",
    "required": ["title", "authors", "venue", "year"],
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string", "minLength": 1},
        "authors": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1},
                    "description": "Full names in the paper's order."},
        "venue": {"type": "string", "minLength": 1, "description": "Journal, conference, or arXiv."},
        "year": {"type": "integer", "minimum": 1600, "maximum": 2200},
        "doi": {"type": "string", "pattern": r"^10\.\d{4,9}/\S+$", "description": "The DOI alone, without https://doi.org/."},
        "url": {"type": "string", "pattern": r"^https?://\S+$", "description": "The paper's page, when it is not its DOI's."},
        "pdf": {"type": "string", "pattern": r"^https?://\S+$", "description": "A PDF anyone can open."},
        "abstract": {"type": "string", "minLength": 1},
        "capabilities": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1},
                         "description": "The package's capability IDs the paper describes; omit for all."},
    },
}


def reference_error(manifest) -> str | None:
    """Why a schema-valid manifest's ``references`` are wrong, or None."""
    declared = {c["id"] for c in manifest.get("capabilities") or []}
    for reference in manifest.get("references") or []:
        unknown = sorted(set(reference.get("capabilities") or []) - declared)
        if unknown:
            return f"Reference {reference['title']!r} names undeclared capabilities: {', '.join(unknown)}"
    return None


def package_references(package, capability=None) -> list[dict]:
    """The papers of a package or, given one of its capabilities, the ones that describe it."""
    return [copy.deepcopy(reference) for reference in package.manifest.get("references") or []
            if capability is None or not reference.get("capabilities") or capability.id in reference["capabilities"]]


def component_references(kind, selector, *, paths=None) -> list[dict]:
    """The papers of the installed component a kind and selector name."""
    from src.app.core.provider_catalog import get_catalog
    found = get_catalog(paths).resolve(kind, selector)
    return package_references(*found) if found else []


def reference_page(reference) -> str | None:
    """The address of a paper's page: its ``url``, or its DOI's."""
    return reference.get("url") or (f"https://doi.org/{reference['doi']}" if reference.get("doi") else None)


def with_references(text, references) -> str:
    """A manifest's text with its ``references`` replaced and everything else as written."""
    current = json.loads(text)["references"]
    for match in re.finditer(r'(?:^([ \t]*)|[{,][ \t]*)"references":\s*', text, re.M):
        value, end = json.JSONDecoder().raw_decode(text, match.end())
        if value == current:
            indent = match[1]  # None in a manifest written on one line
            block = json.dumps(references, indent=indent, ensure_ascii=False).replace("\n", f"\n{indent}")
            return f"{text[:match.end()]}{block}{text[end:]}"
    raise ValueError("The manifest's references could not be found in its text")


def edit_reference(package, reference, key, value) -> dict:
    """Save one key of a paper in the user's own package; None removes the key. Returns the paper as saved."""
    from src.app.core.manifest_schema import validate_manifest_data
    if not package.writable:
        raise ValueError(f"{package.id} is installed, so its papers are read-only")
    file = package.root / ".theta_component.json"
    text = file.read_text(encoding="utf-8")
    papers = json.loads(text).get("references") or []
    if reference not in papers:
        raise ValueError("This paper changed on disk. Reopen the page to edit it")
    edited = {k: v for k, v in {**reference, key: value}.items() if v is not None}
    papers[papers.index(reference)] = edited
    text = with_references(text, papers)
    valid, error = validate_manifest_data(json.loads(text))
    if not valid:
        raise ValueError(error)
    draft = file.with_name(file.name + ".tmp")
    draft.write_text(text, encoding="utf-8")
    os.replace(draft, file)
    return edited


def profile_references(selector, profile, *, paths) -> tuple:
    """The component package a config profile (``model/kogun.yaml``) configures, or None, and its papers."""
    from src.app.config_resolution import GROUP_KINDS
    from src.app.core.requirements import resolve
    package, _ = paths.config_resolver().owner(selector)
    if package is None:
        return None, []
    group, _, name = str(selector).removesuffix(".yaml").partition("/")
    found = resolve(GROUP_KINDS[group], name, profile, paths) if group in GROUP_KINDS else None
    return package, package_references(package, found[1] if found and found[0] is package else None)


def experiment_references(cfg, *, paths=None, plotter=None) -> list[dict]:
    """The papers behind a composed experiment, each once, with the capability IDs it covers in ``used_by``.

    Covers every enabled method's selected components, the tuner, and a figure's ``plotter`` when given.
    """
    from src.app.core.provider_catalog import get_catalog
    from src.app.core.provider_discovery import provider_discovery_snapshot
    from src.app.core.requirements import _walk, method_selections
    from src.app.pipeline.config import parse_methods_dict
    from src.app.workspace import WorkspacePaths
    paths = paths or WorkspacePaths.for_process()
    with provider_discovery_snapshot():
        found = []
        methods = parse_methods_dict(cfg, paths=paths)
        for method in methods.values() if methods else [None]:
            found += [(s.package, s.capability) for s in _walk(method_selections(cfg, method, paths=paths).values())
                      if s.capability is not None]
        tuning = cfg.get("tuning") or {}
        for kind, selector in (("tuner", tuning.get("component")), ("plotter", plotter)):
            resolved = get_catalog(paths).resolve(kind, selector) if selector else None
            if resolved:
                found.append(resolved)
    papers: dict[tuple, dict] = {}
    for package, capability in found:
        for reference in package_references(package, capability):
            reference.pop("capabilities", None)
            paper = papers.setdefault((reference["title"].casefold(), reference["year"]), {**reference, "used_by": []})
            if capability.id not in paper["used_by"]:
                paper["used_by"].append(capability.id)
    return list(papers.values())


def bibtex(reference) -> str:
    """A BibTeX entry for one reference."""
    def ascii_word(text):
        plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
        return re.sub(r"[^A-Za-z0-9]", "", plain).lower()

    def escape(text):
        return re.sub(r"([&%#_$])", r"\\\1", text)

    venue = reference["venue"]
    if venue.casefold() == "arxiv":
        kind, field = "misc", "howpublished"
    elif re.search(r"conference|proceedings of the \d|advances in neural|workshop|symposium", venue, re.I):
        kind, field = "inproceedings", "booktitle"
    else:
        kind, field = "article", "journal"
    words = [ascii_word(w) for w in reference["title"].split()]
    word = next((w for w in words if len(w) > 3), words[0])
    key = f"{ascii_word(reference['authors'][0].split()[-1])}{reference['year']}{word}"
    lines = [("title", "{" + escape(reference["title"]) + "}"), ("author", " and ".join(map(escape, reference["authors"]))),
             (field, escape(venue)), ("year", str(reference["year"]))]
    if reference.get("doi"):
        lines.append(("doi", reference["doi"]))
    link = reference_page(reference) or reference.get("pdf")
    if link:
        lines.append(("url", link))
    return f"@{kind}{{{key},\n" + "".join(f"  {name} = {{{value}}},\n" for name, value in lines) + "}"

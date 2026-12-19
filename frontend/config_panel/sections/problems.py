"""What the verifier found wrong with the open experiment, and the fields it is about.

The panel never judges a config itself: the problems come from ``src.app.verifier``.
"""

import json

from ..controls import ParameterLabel


def describe(problems):
    """One line per distinct problem; the same one in several methods is listed once."""
    lines = {}
    for problem in problems:
        path = list(problem.get("path") or ())
        method = path.pop(1) if len(path) > 2 and path[0] == "methods" else None
        if method is not None:
            path.pop(0)
        key = (".".join(path), problem.get("problem") or problem["message"], problem.get("source") or "")
        lines.setdefault(key, []).append(method)
    result = []
    for (path, message, source), methods in lines.items():
        names = [name for name in methods if name]
        where = f" in {', '.join(names[:3])}{f' and {len(names) - 3} more' if len(names) > 3 else ''}" if names else ""
        result.append((f"{path}{where}: " if path else "") + message + (f" Set in {source}." if source else ""))
    return result


def show(host):
    """Fill the panel's problem list and mark the faulty fields."""
    lines = describe(host.problems)
    host.problems_label.setText("This experiment cannot run:\n" + "\n".join(f"\u2022 {line}" for line in lines) if lines else "")
    host.problems_label.setVisible(bool(lines))


def mark_fields(host):
    """Colour the caption of each faulty setting and explain it in the tooltip."""
    found = {}
    for problem in host.problems:
        path, message = tuple(problem.get("path") or ()), problem.get("problem") or problem["message"]
        found[path] = message
        if len(path) == 4 and path[0] == "methods" and path[2] in ("agent", "model"):
            found[(*path[:2], "training", path[3])] = message  # shown among the training settings
            found[(*path[:2], "tune", f"{path[2]}.{path[3]}")] = message
    for caption in host.container.findChildren(ParameterLabel):
        identity = caption.property("parameterIdentity")
        message = found.get(tuple(json.loads(identity))) if identity else None
        if bool(message) == bool(caption.property("problem")):
            continue
        if message:
            caption.setProperty("plainToolTip", caption.detail_tooltip)
            caption.setToolTip(message)
            caption.setObjectName("configError")
        else:
            caption.setToolTip(caption.property("plainToolTip") or "")
            caption.setObjectName("")
        caption.setProperty("problem", message or None)
        caption.setStyle(caption.style())

"""A page that draws one Vega-Lite spec with the Discussion view's pinned Vega builds (``vendor/``).

Load it with ``QWebEngineView.setHtml(figure_page(spec), VENDOR_URL)`` so the scripts resolve.
Used to show saved figure specs (``*.vl.json``) inside the desktop; nothing is drawn without it.
"""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QUrl

VENDOR_URL = QUrl.fromLocalFile(str(Path(__file__).with_name("vendor")) + "/")

_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<script src="vega.min.js"></script><script src="vega-lite.min.js"></script><script src="vega-embed.min.js"></script>
<style>html, body {{ margin: 0; height: 100%; background: #fff; }} #figure {{ width: 100%; height: 100%; }}
#error {{ font: 13px sans-serif; color: #b00; padding: 12px; }}</style>
</head><body><div id="figure"></div><script>
vegaEmbed("#figure", {spec}, {{actions: false, renderer: "svg"}}).catch(error => {{
  document.body.innerHTML = '<div id="error"></div>';
  document.getElementById("error").textContent = "This figure cannot be drawn: " + (error && error.message || error);
}});
</script></body></html>"""


def figure_page(spec: dict) -> str:
    """The HTML page drawing ``spec``, sized to the view (container sizes fill it)."""
    spec = dict(spec)
    if spec.get("width") == "container" or spec.get("height") == "container":
        spec.setdefault("autosize", {"type": "fit", "contains": "padding"})
    return _PAGE.format(spec=json.dumps(spec).replace("</", "<\\/"))

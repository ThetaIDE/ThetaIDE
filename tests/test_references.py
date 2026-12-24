"""Papers declared in component manifests: validation, lookup, BibTeX and the Reference box."""
import json
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication, QLabel, QToolButton

from discussion_fixtures import build_discussion_workspace
from frontend.discussion import model
from frontend.reference_box import ReferenceBox, ReferenceField
from src.app.core import references
from src.app.core.manifest_schema import validate_manifest_data
from src.app.core.provider_catalog import get_catalog, provider_hash
from src.app.workspace import WorkspacePaths

PAPER = {"title": "Curves & Fixtures", "authors": ["Ada Lóve", "Ben Ode"], "venue": "Journal of Fixtures",
         "year": 2020, "doi": "10.1234/fixture.1", "url": "https://example.org/paper",
         "pdf": "https://example.org/paper.pdf", "abstract": "Fixtures curve."}
SCOPED = {"title": "Only Tables", "authors": ["Cy Dee"], "venue": "arXiv", "year": 2021,
          "capabilities": ["fixture_table"]}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def paths(tmp_path, monkeypatch):
    root = build_discussion_workspace(tmp_path / "workspace")
    monkeypatch.setenv("THETA_WORKSPACE", str(root))
    return WorkspacePaths(root)


def manifest_file(paths):
    return paths.root / "components/fixture_figures/.theta_component.json"


def declare(paths, *papers):
    file = manifest_file(paths)
    file.write_text(json.dumps({**json.loads(file.read_text()), "references": list(papers)}))


@pytest.mark.parametrize("change,problem", [
    ({}, None), ({"doi": "https://doi.org/10.1/x"}, "doi"), ({"isbn": "x"}, "isbn"), ({"pdf": "paper.pdf"}, "pdf"), ({"authors": []}, "authors"),
    ({"year": "2020"}, "year"), ({"capabilities": ["nope"]}, "undeclared capabilities: nope")])
def test_manifest_validation(paths, change, problem):
    data = {**json.loads(manifest_file(paths).read_text()), "references": [{**PAPER, **change}]}
    valid, error = validate_manifest_data(data)
    assert valid is (problem is None)
    assert problem is None or problem in error


def test_references_follow_their_capability(paths):
    declare(paths, PAPER, SCOPED)
    titles = lambda selector: [r["title"] for r in references.component_references("plotter", selector, paths=paths)]
    assert titles("fixture_curve") == ["Curves & Fixtures"]
    assert titles("fixture_table") == ["Curves & Fixtures", "Only Tables"]
    assert titles("missing") == []


def test_references_leave_the_execution_identity_alone(paths):
    before = provider_hash(get_catalog(paths).package("fixture_figures"))
    declare(paths, PAPER)
    package = get_catalog(paths).package("fixture_figures")
    assert package.manifest["references"] and provider_hash(package) == before


def test_a_figure_cites_its_plot_component_once(paths):
    declare(paths, PAPER, PAPER)
    found = model.figure_references(paths, "figs/online", "fixture_curve")
    assert [r["used_by"] for r in found if r["title"] == PAPER["title"]] == [["fixture_curve"]]


def test_an_experiment_cites_its_methods_components(paths):
    from src.app.core.requirements import method_selections
    from src.app.pipeline.config import parse_methods_dict
    cfg = model.target_config(paths, "figs/online")
    selected = next(s for method in parse_methods_dict(cfg, paths=paths).values()
                    for s in method_selections(cfg, method, paths=paths).values() if s.capability is not None)
    file = selected.package.root / ".theta_component.json"
    if not file.is_relative_to(paths.root):
        pytest.skip("the fixture's components are not in its workspace")
    file.write_text(json.dumps({**json.loads(file.read_text()), "references": [PAPER]}))
    found = references.experiment_references(cfg, paths=paths)
    assert selected.capability.id in found[0]["used_by"]


def test_bibtex():
    assert references.bibtex(PAPER) == (
        "@article{love2020curves,\n  title = {{Curves \\& Fixtures}},\n  author = {Ada Lóve and Ben Ode},\n"
        "  journal = {Journal of Fixtures},\n  year = {2020},\n  doi = {10.1234/fixture.1},\n  url = {https://example.org/paper},\n}")
    assert references.bibtex(SCOPED).startswith("@misc{dee2021only,")
    assert references.bibtex({**PAPER, "venue": "International Conference on X"}).startswith("@inproceedings{")


def buttons(box):
    found = {}
    for button in box.findChildren(QToolButton):
        found.setdefault(button.toolTip(), []).append(button)
    return found


def test_a_paper_shows_its_keys_read_only(app, monkeypatch):
    opened = []
    monkeypatch.setattr(ReferenceBox, "_open", staticmethod(opened.append))
    box = ReferenceBox([{**PAPER, "used_by": ["fixture_curve"]}])
    fields = {f.key: f for f in box.findChildren(ReferenceField)}
    assert {key: f.toPlainText() for key, f in fields.items()} == {
        "title": "Curves & Fixtures", "authors": "Ada Lóve, Ben Ode", "venue": "Journal of Fixtures", "year": "2020",
        "doi": "10.1234/fixture.1", "url": PAPER["url"], "pdf": PAPER["pdf"], "abstract": "Fixtures curve.",
        "used_by": "fixture_curve"}
    assert all(f.isReadOnly() for f in fields.values())
    assert not box.papers[0].isHidden()
    buttons(box)["Open PDF"][0].click()
    buttons(box)["Open the paper's page"][0].click()
    assert opened == [PAPER["pdf"], PAPER["url"]]
    assert references.reference_page({"doi": "10.1234/x"}) == "https://doi.org/10.1234/x"


def test_several_papers_fold_to_their_titles(app):
    box = ReferenceBox([PAPER, SCOPED])
    assert [p.isHidden() for p in box.papers] == [True, True]
    assert {"Curves & Fixtures", "Only Tables"} <= {w.text() for w in box.findChildren(QLabel)}
    buttons(box)["Show or hide this paper"][1].click()
    assert [p.isHidden() for p in box.papers] == [True, False]
    assert "doi" not in box.papers[1].fields  # an absent key is not shown read-only
    assert len(buttons(box)["Open PDF"]) == 1  # the second paper has none
    buttons(box)["Copy BibTeX for every paper"][0].click()
    assert QApplication.clipboard().text().count("@") == 2


def test_an_edit_is_saved_in_the_users_own_manifest(app, paths):
    declare(paths, PAPER, SCOPED)
    file = manifest_file(paths)
    before = json.loads(file.read_text())
    package = get_catalog(paths).package("fixture_figures")
    box = ReferenceBox([SCOPED], edit=lambda *change: references.edit_reference(package, *change))
    fields = box.papers[0].fields

    def enter(key, text):
        fields[key].setPlainText(text)
        fields[key].commit()

    enter("authors", "Cy Dee,  Eve Fox")
    enter("year", "2022")
    enter("doi", "10.5555/table")
    saved = {**SCOPED, "authors": ["Cy Dee", "Eve Fox"], "year": 2022, "doi": "10.5555/table"}
    assert json.loads(file.read_text()) == {**before, "references": [PAPER, saved]}
    enter("doi", "")  # an emptied key is removed
    del saved["doi"]
    good = file.read_text()
    assert json.loads(good)["references"][1] == saved
    enter("year", "soon")
    enter("title", "")
    assert file.read_text() == good
    assert fields["year"].property("parameterInvalid") and "year" in fields["year"].toolTip()
    enter("year", "2022")
    assert not fields["year"].property("parameterInvalid")
    declare(paths, PAPER)  # removed on disk meanwhile
    enter("venue", "Elsewhere")
    assert "changed on disk" in fields["venue"].toolTip()


def test_an_installed_package_is_read_only(paths):
    declare(paths, PAPER)
    package = get_catalog(paths).package("fixture_figures")
    package.origin = "hub"
    with pytest.raises(ValueError, match="read-only"):
        references.edit_reference(package, PAPER, "year", 2021)


def test_replacing_references_keeps_the_rest_as_written():
    text = '{\n "a": {"references": [1]}, "list": [1, 2],\n "references": [{"title": "x"}],\n "z": 1\n}\n'
    assert references.with_references(text, [{"title": "é"}]) == (
        '{\n "a": {"references": [1]}, "list": [1, 2],\n "references": [\n  {\n   "title": "é"\n  }\n ],\n "z": 1\n}\n')


def test_hub_card_offers_the_papers(app):
    from frontend.hub.dialog import HubComponentCard
    from src.app.components.models import HubComponent
    base = {"id": "x", "name": "X", "kind": "model", "version": "1.0.0"}
    card = HubComponentCard(HubComponent.from_dict({**base, "references": [PAPER]}), None)
    assert card.act_reference.isVisible()
    card._show_references()
    assert card.references.references == [PAPER]
    card.references.close()
    assert not HubComponentCard(HubComponent.from_dict(base), None).act_reference.isVisible()


def test_a_viewer_without_a_file_renders(app):
    from frontend.config_viewer import ConfigViewer
    viewer = ConfigViewer()
    viewer._render_boxes()
    assert viewer.reference_box is None
    viewer.deleteLater()


@pytest.mark.parametrize("read_only", [False, True])
def test_component_page_keeps_papers_usable(app, paths, monkeypatch, read_only):
    from frontend.config_viewer import ConfigViewer
    monkeypatch.setattr(references, "profile_references", lambda *a, **k: (SimpleNamespace(writable=not read_only), [PAPER]))
    monkeypatch.setattr(ConfigViewer, "_hub_read_only", lambda self: read_only)
    file = paths.root / "widget.yaml"
    file.write_text("size: 3\n")
    viewer = ConfigViewer()
    viewer.load_file(file, "model/widget.yaml")
    assert viewer.reference_box.isEnabled()
    first, second = [w for i in range(viewer.boxes_layout.count())
                     if (w := viewer.boxes_layout.itemAt(i).widget()) is not None and w.property("configBox")][:2]
    assert first.papers[0].fields["title"].isReadOnly() is read_only
    assert first is viewer.reference_box  # above the settings, not below the fold
    assert second.isEnabled() is not read_only
    viewer.deleteLater()

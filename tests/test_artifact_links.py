from urllib.parse import urlencode

import pytest

from src.app.artifact_links import ViewerLink, file_link, main
from src.app.workspace import WorkspacePaths
from workspace_helpers import workspace_paths


def test_cli_round_trips_encoded_document_names(tmp_path, capsys):
    document = tmp_path / "docs" / "run #1 + résumé.md"
    document.parent.mkdir()
    document.write_text("# Results\n", encoding="utf-8")
    main(["doc", str(document.relative_to(tmp_path)), "--workspace", str(tmp_path)])
    link = ViewerLink.parse(capsys.readouterr().out.strip())
    assert link.resolve_file(WorkspacePaths(tmp_path)) == document
    with pytest.raises(ValueError, match="different workspace"):
        link.resolve_file(workspace_paths(tmp_path / "other"))


@pytest.mark.parametrize("path", ["../secret.md", "/etc/test.md", "sub/../other.md", "sub\\other.md"])
def test_rejects_paths_outside_a_viewer_root(path):
    fields = urlencode({"workspace": "test", "path": path})
    with pytest.raises(ValueError, match="relative path"):
        ViewerLink.parse(f"thetaide://open/v1/doc?{fields}")


def test_rejects_symlink_outside_document_root(tmp_path):
    paths = WorkspacePaths(tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "outside.md").touch()
    target = tmp_path / "docs" / "public.md"
    target.symlink_to(tmp_path / "outside.md")
    with pytest.raises(ValueError, match="unavailable"):
        ViewerLink("doc", paths.identity, target.name).resolve_file(paths)
    with pytest.raises(ValueError, match="outside"):
        file_link(paths, "doc", target)


def test_rejects_ambiguous_query():
    with pytest.raises(ValueError, match="invalid parameters"):
        ViewerLink.parse("thetaide://open/v1/doc?workspace=test&path=doc.md&path=other.md")

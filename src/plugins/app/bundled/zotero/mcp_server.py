"""Stdio MCP entry point for a workspace's selected Zotero collections."""

import argparse
from pathlib import Path
from typing import Annotated, Any

from src.app.api.workspace import WorkspacePaths

from .library import CollectionSelection, ZoteroLibrary


def create_server(library: ZoteroLibrary):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    from pydantic import Field

    server = FastMCP(
        "Theta Zotero", instructions="Search and cite literature from the Zotero collections selected in Theta IDE."
    )
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

    @server.tool(annotations=read_only)
    def search_literature(query: str = "", limit: Annotated[int, Field(ge=1, le=50)] = 10) -> list[dict[str, Any]]:
        """Search selected collections by title, author, date, publication, DOI or tag. Use an empty query to browse."""
        return library.search(query, limit)

    @server.tool(annotations=read_only)
    def get_reference(key: str) -> dict[str, Any]:
        """Get the abstract, source URL and BibTeX for an item key returned by search_literature."""
        return library.reference(key)

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path, help="Theta workspace root")
    parser.add_argument("--data-dir", type=Path, help="Override the workspace state directory")
    args = parser.parse_args()
    paths = WorkspacePaths(args.workspace, data_dir=args.data_dir)
    try:
        server = create_server(ZoteroLibrary(CollectionSelection(paths.data_dir)))
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        parser.exit(1, 'Install the Zotero MCP extra with pip install "theta-ide[zotero]".\n')
    server.run(transport="stdio")


if __name__ == "__main__":
    main()

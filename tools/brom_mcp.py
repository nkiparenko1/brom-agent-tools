"""Stdio MCP server with a finite Brom read-only tool set."""

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from mcp.server.fastmcp import FastMCP

from brom_client import BromError, BromReadOnlyClient, Profile, encode, parse_params


def build_server(client):
    server = FastMCP("brom-read-only")

    def bounded(operation, *args, **kwargs):
        try:
            result = encode(operation(*args, **kwargs))
        except BromError as error:
            return {"error": error.code, "brom_code": error.brom_code,
                    "message": str(error), "retryable": error.retryable}
        except ValueError:
            return {"error": "INVALID_ARGUMENT"}
        if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > 64000:
            return {"error": "RESPONSE_LIMIT", "message": "Narrow the requested scope"}
        return result

    @server.tool()
    def query(text: str, params: dict[str, str] | None = None, limit: int = 20) -> dict[str, Any]:
        """Run a read-only query with string or prefixed typed parameters."""
        try:
            values = parse_params((params or {}).items())
        except BromError as error:
            return {"error": error.code}
        return bounded(client.preview, text, values, max_rows=min(limit, 100), max_bytes=48000)

    @server.tool()
    def describe_metadata(name: str) -> dict[str, Any]:
        """Read the metadata card for a qualified object name."""
        return bounded(client.describe_metadata, name)

    @server.tool()
    def resolve_metadata_path(root: str, path: str) -> dict[str, Any]:
        """Follow reference fields from a qualified object to a field path."""
        return bounded(client.resolve_metadata_path, root, path)

    @server.tool()
    def access_context(objects: str) -> dict[str, Any]:
        """Read the current user's access context for named objects."""
        return bounded(client.access_context, objects)

    @server.tool()
    def extensions() -> dict[str, Any]:
        """Read the publication's extension cards."""
        return bounded(client.extensions)

    @server.tool()
    def capabilities() -> dict[str, Any]:
        """Report which read operations are advertised by the publication."""
        return bounded(client.capabilities)

    @server.tool()
    def network_stats() -> dict[str, Any]:
        """Return cumulative SOAP calls and elapsed time."""
        return client.stats()

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("work", "local"), required=True)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--publish-url")
    args = parser.parse_args()
    if (args.target == "local") != bool(args.publish_url):
        parser.error("--publish-url is required for local and forbidden for work")

    sys.path.insert(0, str(Path(__file__).with_name("brom-query")))
    from client import load_dev_env, normalize_publication_url

    env = load_dev_env(args.repo_root / ".dev.env")
    prefix = "IBServer_" if args.target == "work" else "IB_"
    publication = args.publish_url or env.get("IBServer_PUBLISH_URL", "")
    profile = Profile(args.target, normalize_publication_url(publication),
                      env.get(prefix + "USER", ""), env.get(prefix + "PASSWORD", ""))
    build_server(BromReadOnlyClient(profile)).run(transport="stdio")


if __name__ == "__main__":
    main()

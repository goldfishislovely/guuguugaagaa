"""Entry point for `python -m freefall.windows_app` (FREEFALL // ULTRON v2.0)."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="freefall.windows_app")
    parser.add_argument("--smoke-check", action="store_true", help="Verify Qt HUD creation offscreen and exit.")
    parser.add_argument("--doctor", action="store_true", help="Run native Windows/audio/UI/API diagnostics.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output for --doctor.")
    parser.add_argument("--mcp", action="store_true", help="Serve JSON-RPC 2.0 MCP tools over stdio.")
    parser.add_argument("--print-mcp-config", action="store_true", help="Print MCP client config JSON and exit.")
    args = parser.parse_args(argv)

    if args.print_mcp_config:
        from .mcp_server import print_mcp_config

        print_mcp_config()
        return 0

    from .settings import AppSettings, SecretsStore

    secrets = SecretsStore()
    settings = AppSettings.load(secrets.root)

    if args.doctor:
        from .doctor import run_doctor

        return run_doctor(settings, secrets, as_json=args.json)

    if args.mcp:
        from .mcp_server import serve_stdio

        return serve_stdio(settings)

    from .hud import run_app

    return run_app(smoke_check=args.smoke_check)


if __name__ == "__main__":
    sys.exit(main())

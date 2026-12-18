"""PyInstaller kirish nuqtasi: HR-Agent-MCP.exe (konsolli) — Claude Desktop uchun MCP server (stdio).

HR-Agent.exe oynasiz (console=False) yig'iladi, unda stdin/stdout yo'q — shuning uchun MCP alohida konsolli .exe.
Claude Desktop uni oynasiz ishga tushiradi. --install-claude / --uninstall-claude — Claude Desktop sozlamasi.
"""
import sys

from recruiter.mcp_server import main

if __name__ == "__main__":
    sys.exit(main())

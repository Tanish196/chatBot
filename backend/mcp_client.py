"""
MCP (Model Context Protocol) Client Integration for Local Chatbot.

Provides connection to self-hosted, free-tier MCP servers (specifically the
official Filesystem MCP Server via stdio).
Does NOT implement any local MCP server; connects strictly as a client.
"""

import asyncio
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from langchain_mcp_adapters.client import MultiServerMCPClient

logger = logging.getLogger("chatbot.mcp")

# Default directory allowed for Filesystem MCP access: project root
DEFAULT_ALLOWED_DIR = Path(__file__).resolve().parent.parent


def get_allowed_directory() -> Path:
    """Return the allowed directory path for Filesystem MCP access."""
    custom_dir = os.getenv("MCP_FILESYSTEM_PATH")
    if custom_dir:
        path = Path(custom_dir).resolve()
        if path.exists():
            return path
        logger.warning("Configured MCP_FILESYSTEM_PATH '%s' does not exist; falling back to %s", custom_dir, DEFAULT_ALLOWED_DIR)
    return DEFAULT_ALLOWED_DIR


def get_npx_command() -> str:
    """Detect appropriate npx command executable for current platform."""
    npx_which = shutil.which("npx")
    if npx_which:
        return npx_which
    return "npx.cmd" if os.name == "nt" else "npx"


def format_mcp_result(result: Any) -> str:
    """Convert MCP tool call output into a clean string for the LLM context."""
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        text_parts = []
        for item in result:
            if isinstance(item, dict):
                if "text" in item and item["text"]:
                    text_parts.append(str(item["text"]))
                elif "content" in item:
                    text_parts.append(str(item["content"]))
                else:
                    text_parts.append(json.dumps(item))
            elif hasattr(item, "text") and item.text:
                text_parts.append(str(item.text))
            elif hasattr(item, "content"):
                text_parts.append(str(item.content))
            else:
                text_parts.append(str(item))
        return "\n".join(text_parts).strip()
    if isinstance(result, dict):
        if "text" in result:
            return str(result["text"]).strip()
        if "content" in result:
            return format_mcp_result(result["content"])
        return json.dumps(result, indent=2)
    return str(result).strip()


class MCPClientManager:
    """Manages MCP client connections to self-hosted free-tier MCP servers."""

    def __init__(self, allowed_directory: Optional[Path] = None):
        self.allowed_dir = allowed_directory or get_allowed_directory()
        self.npx_cmd = get_npx_command()
        self.client: Optional[MultiServerMCPClient] = None
        self.tools: Dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._initialized = False

    async def initialize(self) -> None:
        """Initialize MCP client and load available tools from Filesystem MCP server."""
        if self._initialized:
            return

        async with self._lock:
            if self._initialized:
                return

            logger.info(
                "Initializing Filesystem MCP Client (allowed directory: %s, npx: %s)",
                self.allowed_dir,
                self.npx_cmd,
            )

            try:
                self.client = MultiServerMCPClient({
                    "filesystem": {
                        "command": self.npx_cmd,
                        "args": [
                            "-y",
                            "@modelcontextprotocol/server-filesystem",
                            str(self.allowed_dir),
                        ],
                        "transport": "stdio",
                    }
                })

                tools_list = await self.client.get_tools()
                self.tools = {tool.name: tool for tool in tools_list}
                self._initialized = True
                logger.info(
                    "MCP Client successfully loaded %d tools: %s",
                    len(self.tools),
                    list(self.tools.keys()),
                )
            except Exception as exc:
                logger.error("Failed to initialize MCP client: %s", exc, exc_info=True)
                raise

    def get_tool(self, tool_name: str) -> Optional[Any]:
        return self.tools.get(tool_name)

    def list_tool_names(self) -> List[str]:
        return list(self.tools.keys())

    def get_display_name(self, tool_name: str) -> str:
        """User-friendly display name for SSE events and UI tool tags."""
        display_map = {
            "read_text_file": "Read File (MCP)",
            "read_file": "Read File (MCP)",
            "read_multiple_files": "Read Files (MCP)",
            "write_file": "Write File (MCP)",
            "edit_file": "Edit File (MCP)",
            "create_directory": "Create Folder (MCP)",
            "list_directory": "List Directory (MCP)",
            "list_directory_with_sizes": "List Directory (MCP)",
            "directory_tree": "Directory Tree (MCP)",
            "move_file": "Move File (MCP)",
            "search_files": "Search Files (MCP)",
            "get_file_info": "File Info (MCP)",
            "list_allowed_directories": "Allowed Dirs (MCP)",
        }
        if tool_name in display_map:
            return display_map[tool_name]
        if tool_name in self.tools:
            return f"{tool_name} (MCP)"
        return tool_name

    def normalize_arguments(self, tool_name: str, args: Any) -> Dict[str, Any]:
        """Normalize parsed arguments into the schema expected by the MCP tool."""
        if isinstance(args, str):
            clean_str = args.strip()
            # Try parsing as JSON first
            if clean_str.startswith("{") and clean_str.endswith("}"):
                try:
                    parsed = json.loads(clean_str)
                    if isinstance(parsed, dict):
                        return self._resolve_paths(parsed)
                except Exception:
                    pass

            # Map raw string argument based on the tool's primary expected parameter
            tool = self.tools.get(tool_name)
            expected_args = getattr(tool, "args", {}) if tool else {}

            if "path" in expected_args:
                return self._resolve_paths({"path": clean_str})
            elif "paths" in expected_args:
                return self._resolve_paths({"paths": [clean_str]})
            elif "query" in expected_args:
                return {"query": clean_str}
            elif not expected_args:
                return {}
            else:
                first_key = next(iter(expected_args.keys()), "path")
                return {first_key: clean_str}

        elif isinstance(args, dict):
            return self._resolve_paths(args)

        return {}

    def _resolve_paths(self, args_dict: Dict[str, Any]) -> Dict[str, Any]:
        """Ensure file/dir paths are valid strings and resolve relative paths against allowed_dir."""
        resolved = dict(args_dict)

        if "path" in resolved and isinstance(resolved["path"], str):
            p = resolved["path"].strip()
            # If path is relative (e.g. "backend/main.py" or "./README.md"), resolve relative to allowed_dir
            if p and not Path(p).is_absolute() and not p.startswith(("\\\\", "/")):
                resolved["path"] = str((self.allowed_dir / p).resolve())
            else:
                # Normalize slashes
                resolved["path"] = str(Path(p))

        if "paths" in resolved and isinstance(resolved["paths"], list):
            new_paths = []
            for item in resolved["paths"]:
                if isinstance(item, str):
                    p = item.strip()
                    if p and not Path(p).is_absolute():
                        new_paths.append(str((self.allowed_dir / p).resolve()))
                    else:
                        new_paths.append(str(Path(p)))
                else:
                    new_paths.append(item)
            resolved["paths"] = new_paths

        return resolved

    async def execute_tool(self, tool_name: str, raw_args: Any) -> str:
        """Execute an MCP tool and return the formatted result."""
        if not self._initialized:
            await self.initialize()

        tool = self.tools.get(tool_name)
        if not tool:
            return f"ERROR: MCP tool '{tool_name}' not found. Available MCP tools: {list(self.tools.keys())}"

        params = self.normalize_arguments(tool_name, raw_args)
        logger.info("[mcp:execute] tool=%s params=%s", tool_name, params)

        try:
            raw_result = await tool.ainvoke(params)
            formatted = format_mcp_result(raw_result)
            if not formatted:
                return f"[SUCCESS: {tool_name} completed with no text output]"
            return formatted
        except Exception as exc:
            logger.error("[mcp:execute] Error running %s with %s: %s", tool_name, params, exc)
            return f"MCP_TOOL_ERROR: {exc}"

    def get_prompt_documentation(self) -> str:
        """Generate prompt instructions describing the self-hosted free-tier MCP tools."""
        allowed_path_str = str(self.allowed_dir)
        return f"""SELF-HOSTED FREE-TIER MCP TOOLS (Filesystem MCP Server):
You have access to a local, self-hosted Filesystem MCP (Model Context Protocol) Server.
This server runs locally on your machine with zero 3rd-party cloud dependencies or costs.
Allowed workspace directory: {allowed_path_str}

WHEN TO USE FILESYSTEM MCP TOOLS:
- ONLY use these tools when the user explicitly asks about local files, folders, source code, or documents inside the workspace ({allowed_path_str}).
- NEVER use Filesystem MCP tools for general knowledge, people, celebrities, movies, news, or anything outside the local filesystem.

Available Filesystem MCP Tools:
- list_directory(path): Lists all files and folders in the specified directory.
- list_directory_with_sizes(path, sortBy="name"|"size"): Lists files and folders with exact file sizes in bytes.
- read_text_file(path, head=N, tail=N): Reads text file contents. Use 'head' or 'tail' to read specific lines.
- read_multiple_files(paths): Reads contents of multiple text files simultaneously.
- write_file(path, content): Creates or overwrites a text file with given content.
- edit_file(path, edits): Applies line-based replacements to a file.
- create_directory(path): Creates a directory or nested directories.
- directory_tree(path, excludePatterns=[]): Returns a recursive tree view of directories and files.
- search_files(path, pattern, excludePatterns=[]): Searches recursively for files matching a glob pattern (e.g., "*.py", "**/*.json").
- get_file_info(path): Retrieves file metadata (size, created/modified timestamps, permissions).
- move_file(source, destination): Renames or moves a file or directory.
- list_allowed_directories(): Lists the root directories permitted for filesystem access."""


# Global singleton instance
mcp_manager = MCPClientManager()
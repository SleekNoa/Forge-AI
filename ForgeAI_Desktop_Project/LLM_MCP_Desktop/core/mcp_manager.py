import asyncio
import os
from mcp import Client, StdioServerParameters

class MCPManager:
    """Small adapter around the official MCP Python SDK."""

    def __init__(self, config):
        self.config = config
        self._tool_index = {}

    def _server(self, name):
        for s in self.config.get("mcp_servers", []):
            if s["name"] == name:
                return s
        raise KeyError(f"Unknown MCP server: {name}")

    def _get_env(self, server):
        """Merge server env with current process environment."""
        env = os.environ.copy()
        if server.get("env"):
            env.update(server["env"])
        return env

    async def _list_async(self, server):
        if server.get("transport") == "http":
            async with Client(server["url"]) as client:
                result = await client.list_tools()
                return [{"name": x.name, "description": x.description or "", "input_schema": x.input_schema}
                        for x in result.tools]
        params = StdioServerParameters(
            command=server["command"],
            args=server.get("args", []),
            env=self._get_env(server),
        )
        async with Client(params) as client:
            result = await client.list_tools()
            return [{"name": x.name, "description": x.description or "", "input_schema": x.input_schema}
                    for x in result.tools]

    def list_tools(self, name):
        return asyncio.run(self._list_async(self._server(name)))

    def openai_tools(self):
        output = []
        self._tool_index.clear()
        for server in self.config.get("mcp_servers", []):
            try:
                tools = self.list_tools(server["name"])
            except Exception:
                continue
            for tool in tools:
                # Tool names must be unique in the LLM function namespace.
                safe_name = f"{server['name']}__{tool['name']}"
                self._tool_index[safe_name] = (server["name"], tool["name"])
                output.append({
                    "type": "function",
                    "function": {
                        "name": safe_name,
                        "description": tool["description"],
                        "parameters": tool["input_schema"],
                    }
                })
        return output

    async def _call_async(self, server, tool_name, args):
        if server.get("transport") == "http":
            async with Client(server["url"]) as client:
                result = await client.call_tool(tool_name, args)
                return self._result(result)
        params = StdioServerParameters(
            command=server["command"],
            args=server.get("args", []),
            env=self._get_env(server),
        )
        async with Client(params) as client:
            result = await client.call_tool(tool_name, args)
            return self._result(result)

    def _result(self, result):
        if getattr(result, "structured_content", None) is not None:
            return result.structured_content
        output = []
        for x in getattr(result, "content", []):
            text = getattr(x, "text", str(x))
            # Always sanitize to avoid encoding issues in Windows console
            output.append(text.encode('utf-8', errors='replace').decode('utf-8'))
        return output

    def call_tool(self, safe_name, args):
        if safe_name not in self._tool_index:
            # Refresh index if this process is newly started.
            self.openai_tools()
        server_name, tool_name = self._tool_index[safe_name]
        result = asyncio.run(self._call_async(self._server(server_name), tool_name, args))
        return result

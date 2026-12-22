# Agent Desktop

A deliberately small Windows desktop shell for any LLM/agent with:

- Copilot-style conversation UI
- Local SQLite conversation history
- Configurable OpenAI-compatible LLM endpoint
- MCP server library
- MCP tool discovery
- MCP tool execution through the agent loop
- HTTP (Streamable HTTP) and local stdio MCP servers
- Single-user, local-first design

## Why this architecture

The goal is **low overhead and low maintenance**, not a full enterprise agent platform.

The application owns four things:

1. **UI** - chat, conversations, settings, MCP library
2. **Persistence** - SQLite, one local database
3. **API adapter** - one OpenAI-compatible HTTP interface
4. **MCP adapter** - official MCP Python SDK

Everything else can remain external. Your MCP servers can reach databases, files, engineering systems, APIs, or other services without putting those integrations into this desktop application's core.

The official MCP Python SDK supports both stdio and Streamable HTTP clients, so the application does not need its own protocol implementation.

## Quick start

1. Install Python 3.12 on Windows.
2. Double-click `run.bat`.
3. Open Settings.
4. Set the API Base URL and Model.
5. Add MCP servers under MCP Library.
6. Start chatting.

### Example local Ollama configuration

Base URL:
`http://127.0.0.1:11434/v1`

Model:
`llama3.2`

The endpoint must expose an OpenAI-compatible `/chat/completions` API.

### Example OpenAI configuration

Base URL:
`https://api.openai.com/v1`

Model:
`gpt-4`

### Example Claude/Codex configuration

Base URL:
`https://api.anthropic.com/v1`

Model:
`claude-3-5-sonnet-20241022`

### Example GitHub Copilot configuration

Base URL:
`https://api.github.com/v1`

Model:
`gpt-4`

### Example MCP HTTP server

In MCP Library, add:

- Name: `microsoft-learn`
- Transport: `http`
- URL: `https://learn.microsoft.com/api/mcp`

### Example MCP stdio server

- Name: `weather`
- Transport: `stdio`
- Command: `node`
- Arguments: `["C:\\path\\to\\mcp-weather\\index.js"]`

## Build a standalone EXE

After the first run creates `.venv`:

`build_exe.bat`

The result is:

`dist\AgentDesktop.exe`

The app keeps its `config.json` and `data\agent.db` beside the executable when run from the project directory.

## Features

### Conversation Management
- Click conversations in the sidebar to switch
- Right-click for context menu: **Delete conversation** or **Cancel**
- Delete shows confirmation dialog before removing

### MCP Server Library
- Add HTTP or stdio-based MCP servers
- Discover available tools from each server
- Tools are automatically exposed to the connected API

### Settings
- Configure any OpenAI-compatible endpoint
- Set model, API key, and system prompt
- Works with local (Ollama) or hosted (OpenAI, Claude, Copilot) APIs

### Token Usage Tracking
- Shows `prompt_tokens`, `completion_tokens`, `total_tokens` in the Tool Activity panel
- Accurately tracks when MCP tools are used vs regular LLM responses

### Speech-to-Text
- Click the microphone button to use voice input
- Uses Google Web Speech API for recognition

## Security note

This is intentionally a prototype. API keys are stored in local `config.json`, not Windows Credential Manager. For an internal or production deployment, move secrets to Windows Credential Manager or environment variables and add MCP authorization/approval policies.

## Recent Updates

- Token usage tracking with accurate `tool_used` flag
- Fixed tool detection to avoid false positives (search vs find file)
- Added unit tests and functional tests for token usage
- Speech-to-text feature with Google Web Speech API
import json
from pathlib import Path

DEFAULTS = {
    "base_url": "http://127.0.0.1:11434/v1",
    "model": "llama3.2",
    "api_key": "",
    "system_prompt": "You are a helpful engineering assistant. Use available MCP tools when they are useful.",
    "mcp_servers": []
}

def load_config(path: Path):
    if not path.exists():
        save_config(DEFAULTS.copy(), path)
        return DEFAULTS.copy()
    data = json.loads(path.read_text(encoding="utf-8"))
    merged = DEFAULTS.copy()
    merged.update(data)
    return merged

def save_config(config, path: Path):
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")

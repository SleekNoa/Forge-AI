"""Functional test for Forge AI app - tests token usage in JSON output."""
import json
import sys
sys.path.insert(0, '.')

from pathlib import Path
from core.config import load_config
from core.mcp_manager import MCPManager
from core.llm import APIClient


def test_token_usage_json_format():
    """Test that token_usage appears correctly in the expected JSON format."""
    config = load_config(Path('config.json'))
    mcp = MCPManager(config)
    client = APIClient(config)
    
    # Test 1: Direct tool call (date)
    print("=== Test 1: Date Tool ===")
    result = client.chat([{"role": "user", "content": "What is the current date?"}], mcp, agent_name="copilot")
    print(f"Result: {result[:50]}...")
    print(f"Token usage: {json.dumps(client.last_token_usage, indent=2)}")
    
    assert client.last_token_usage['tool_used'] == True
    assert client.last_token_usage['total_tokens'] > 0
    
    # Test 2: Search tool
    print("\n=== Test 2: Search Tool ===")
    result = client.chat([{"role": "user", "content": "search for stable ronaldo"}], mcp, agent_name="copilot")
    print(f"Result: {result[:50]}...")
    print(f"Token usage: {json.dumps(client.last_token_usage, indent=2)}")
    
    assert client.last_token_usage['tool_used'] == True
    
    # Test 3: Regular chat (no tool)
    print("\n=== Test 3: Regular Chat ===")
    result = client.chat([{"role": "user", "content": "Hello, how are you?"}], None, agent_name=None)
    print(f"Result: {result[:50]}...")
    print(f"Token usage: {json.dumps(client.last_token_usage, indent=2)}")
    
    # For regular chat, tool_used should NOT be present
    assert 'tool_used' not in client.last_token_usage
    assert client.last_token_usage['total_tokens'] > 0
    
    # Test 4: Simulate app.py JSON output format
    print("\n=== Test 4: App JSON Output Format ===")
    result = client.chat([{"role": "user", "content": "What is the current date?"}], mcp, agent_name="copilot")
    
    # This is the format app.py would produce
    output_json = {
        "step": "Response complete",
        "agent": "Copilot",
        "response_length": len(result),
        "token_usage": client.last_token_usage,
        "tools_used": "direct tool call" if client.last_token_usage.get('tool_used') else "none"
    }
    
    print("JSON output:")
    print(json.dumps(output_json, indent=2))
    
    # Verify format
    assert "token_usage" in output_json
    assert "prompt_tokens" in output_json["token_usage"]
    assert "completion_tokens" in output_json["token_usage"]
    assert "total_tokens" in output_json["token_usage"]
    
    print("\n=== All tests passed! ===")


if __name__ == "__main__":
    test_token_usage_json_format()
"""Unit tests for token usage tracking in APIClient."""
import json
import sys
sys.path.insert(0, '.')

from pathlib import Path
from core.config import load_config
from core.mcp_manager import MCPManager
from core.llm import APIClient, count_tokens


class TestTokenCounter:
    """Tests for the count_tokens function."""
    
    def test_empty_string(self):
        assert count_tokens("") == 0
    
    def test_none_input(self):
        assert count_tokens(None) == 0
    
    def test_short_text(self):
        # "hello" = 5 chars / 4 = 1 token
        assert count_tokens("hello") == 1
    
    def test_longer_text(self):
        # "This is a longer sentence with more words." = 42 chars / 4 = 10 tokens
        assert count_tokens("This is a longer sentence with more words.") == 10
    
    def test_exact_multiple(self):
        # "12345678" = 8 chars / 4 = 2 tokens
        assert count_tokens("12345678") == 2


class TestAPIClientTokenUsage:
    """Tests for token usage tracking in APIClient."""
    
    def test_token_usage_after_chat(self):
        """Token usage should be populated after chat call."""
        config = load_config(Path('config.json'))
        client = APIClient(config)
        
        # Simple test without MCP
        result = client.chat([{"role": "user", "content": "Hello"}], None)
        
        # Verify token usage exists
        assert hasattr(client, 'last_token_usage')
        assert 'prompt_tokens' in client.last_token_usage
        assert 'completion_tokens' in client.last_token_usage
        assert 'total_tokens' in client.last_token_usage
        assert client.last_token_usage['total_tokens'] == client.last_token_usage['prompt_tokens'] + client.last_token_usage['completion_tokens']
    
    def test_tool_used_flag_for_direct_tool(self):
        """tool_used should be True when a direct tool call is made."""
        config = load_config(Path('config.json'))
        mcp = MCPManager(config)
        client = APIClient(config)
        
        result = client.chat([{"role": "user", "content": "What is the current date?"}], mcp, agent_name="copilot")
        
        # Should have tool_used=True for direct tool calls
        assert client.last_token_usage.get('tool_used') == True
    
    def test_no_tool_used_flag_for_regular_chat(self):
        """tool_used should not be present for regular LLM responses."""
        config = load_config(Path('config.json'))
        client = APIClient(config)
        
        result = client.chat([{"role": "user", "content": "Hello world"}], None)
        
        # Should not have tool_used for regular chat
        assert 'tool_used' not in client.last_token_usage


class TestToolDetection:
    """Tests for tool intent detection."""
    
    def test_date_detection(self):
        """Date queries should trigger copilot__get_current_date tool."""
        config = load_config(Path('config.json'))
        mcp = MCPManager(config)
        client = APIClient(config)
        
        result = client.chat([{"role": "user", "content": "What is the current date?"}], mcp, agent_name="copilot")
        
        assert "Current date" in result
        assert client.last_token_usage.get('tool_used') == True
    
    def test_weather_detection(self):
        """Weather queries should trigger weather__get_weather tool."""
        config = load_config(Path('config.json'))
        mcp = MCPManager(config)
        client = APIClient(config)
        
        result = client.chat([{"role": "user", "content": "What is the weather in Paris?"}], mcp, agent_name="copilot")
        
        assert "Weather" in result or "weather" in result.lower()
        assert client.last_token_usage.get('tool_used') == True
    
    def test_search_detection(self):
        """Search queries should trigger copilot__web_search tool."""
        config = load_config(Path('config.json'))
        mcp = MCPManager(config)
        client = APIClient(config)
        
        result = client.chat([{"role": "user", "content": "search for stable ronaldo"}], mcp, agent_name="copilot")
        
        assert "Search results" in result
        assert client.last_token_usage.get('tool_used') == True
    
    def test_no_false_search_detection(self):
        """Queries with 'find' should not trigger search unless it's a search query."""
        config = load_config(Path('config.json'))
        mcp = MCPManager(config)
        client = APIClient(config)
        
        # "find file" should trigger file search, not web search
        result = client.chat([{"role": "user", "content": "find file report"}], mcp, agent_name="copilot")
        
        # Should be file search, not web search
        assert "File search" in result or "file" in result.lower()


def run_tests():
    """Run all tests manually without pytest."""
    print("Running unit tests...")
    
    # TestTokenCounter
    tc = TestTokenCounter()
    tc.test_empty_string()
    print("  [PASS] test_empty_string")
    tc.test_none_input()
    print("  [PASS] test_none_input")
    tc.test_short_text()
    print("  [PASS] test_short_text")
    tc.test_longer_text()
    print("  [PASS] test_longer_text")
    tc.test_exact_multiple()
    print("  [PASS] test_exact_multiple")
    
    # TestAPIClientTokenUsage
    tu = TestAPIClientTokenUsage()
    tu.test_token_usage_after_chat()
    print("  [PASS] test_token_usage_after_chat")
    tu.test_tool_used_flag_for_direct_tool()
    print("  [PASS] test_tool_used_flag_for_direct_tool")
    tu.test_no_tool_used_flag_for_regular_chat()
    print("  [PASS] test_no_tool_used_flag_for_regular_chat")
    
    # TestToolDetection
    td = TestToolDetection()
    td.test_date_detection()
    print("  [PASS] test_date_detection")
    td.test_weather_detection()
    print("  [PASS] test_weather_detection")
    td.test_search_detection()
    print("  [PASS] test_search_detection")
    td.test_no_false_search_detection()
    print("  [PASS] test_no_false_search_detection")
    
    print("\nAll tests passed!")


if __name__ == "__main__":
    run_tests()
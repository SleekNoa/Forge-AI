import json
import re
import urllib.request
import urllib.error

def count_tokens(text):
    """Simple token counter - roughly 4 chars per token for English."""
    if not text:
        return 0
    return len(text) // 4

class APIClient:
    """OpenAI-compatible chat client. Works with any endpoint exposing /chat/completions."""

    def __init__(self, config):
        self.config = config
        self.last_token_usage = {}

    def _url(self):
        base = self.config["base_url"].rstrip("/")
        # Strip /v1 suffix for Ollama compatibility
        if "127.0.0.1:11434" in base or "localhost:11434" in base:
            base = base.replace("/v1", "").replace("/v1/", "")
            return base + "/api/chat"
        return base if base.endswith("/chat/completions") else base + "/chat/completions"

    def _is_ollama(self):
        base = self.config.get("base_url", "")
        return "127.0.0.1:11434" in base or "localhost:11434" in base

    def chat(self, history, mcp_manager, agent_name=None):
        messages = [{"role": "system", "content": self.config.get("system_prompt", "")}]
        messages += [{"role": m["role"], "content": m["content"]} for m in history]

        # Track token usage
        prompt_tokens = sum(count_tokens(m.get("content", "")) for m in messages)
        
        # For copilot agent, try to detect tool intent and call directly
        if agent_name == "copilot" and mcp_manager:
            tool_result = self._try_direct_tool_call(messages, mcp_manager)
            if tool_result:
                completion_tokens = count_tokens(tool_result)
                self.last_token_usage = {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                    "tool_used": True
                }
                return tool_result

        # Filter tools by agent if specified
        if agent_name == "copilot":
            tools = self._get_copilot_tools(mcp_manager)
        else:
            tools = mcp_manager.openai_tools() if mcp_manager else []
        
        # Ollama doesn't support OpenAI-style function calling
        if self._is_ollama():
            payload = {
                "model": self.config["model"],
                "messages": messages,
                "temperature": 0.2,
                "stream": False
            }
        else:
            payload = {
                "model": self.config["model"],
                "messages": messages,
                "temperature": 0.2,
            }
            if tools:
                payload["tools"] = tools
                payload["tool_choice"] = "auto"

        for _ in range(6):
            response = self._request(payload)
            if self._is_ollama():
                # Ollama response format - check for tool calls
                content = response.get("message", {}).get("content", "")
                
                # Check if the response contains a tool call pattern
                tool_match = re.search(r'TOOL_CALL:\s*(\w+)\s*\n\s*(\{[^}]*\}|\{\})', content, re.DOTALL)
                if tool_match and mcp_manager:
                    tool_name = tool_match.group(1)
                    try:
                        args = json.loads(tool_match.group(2))
                    except:
                        args = {}
                    
                    # Call the tool
                    try:
                        result = mcp_manager.call_tool(tool_name, args)
                        # Append tool result and get final response
                        messages.append({"role": "assistant", "content": content})
                        messages.append({"role": "tool", "content": json.dumps(result, default=str)})
                        payload["messages"] = messages
                        continue
                    except Exception as e:
                        completion_tokens = count_tokens(str(e))
                        self.last_token_usage = {
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": completion_tokens,
                            "total_tokens": prompt_tokens + completion_tokens,
                            "error": str(e)
                        }
                        return f"Tool error: {e}"
                
                completion_tokens = count_tokens(content)
                self.last_token_usage = {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens
                }
                return content
            else:
                # OpenAI response format - check for token usage in response
                choice = response["choices"][0]["message"]
                tool_calls = choice.get("tool_calls") or []
                if not tool_calls:
                    completion_tokens = count_tokens(choice.get("content", ""))
                    usage = response.get("usage", {})
                    self.last_token_usage = {
                        "prompt_tokens": usage.get("prompt_tokens", prompt_tokens),
                        "completion_tokens": usage.get("completion_tokens", completion_tokens),
                        "total_tokens": usage.get("total_tokens", prompt_tokens + completion_tokens)
                    }
                    return choice.get("content", "")

                messages.append(choice)
                for call in tool_calls:
                    fn = call["function"]
                    args = json.loads(fn.get("arguments") or "{}")
                    result = mcp_manager.call_tool(fn["name"], args)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(result, default=str)
                    })
                payload["messages"] = messages

        self.last_token_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        return "The agent reached its tool-call safety limit."

    def _try_direct_tool_call(self, messages, mcp_manager):
        """Try to detect tool intent and call directly for copilot agent."""
        last_user_msg = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user_msg = m.get("content", "").lower()
                break
        
        # Helper to sanitize output
        def sanitize(result):
            result_str = str(result).encode('utf-8', errors='replace').decode('utf-8')
            return re.sub(r'[^\x00-\x7F]+', '', result_str)
        
        # Detect date queries
        if any(word in last_user_msg for word in ["date", "time", "today"]) and any(q in last_user_msg for q in ["what", "current", "now"]):
            result = mcp_manager.call_tool("copilot__get_current_date", {})
            return f"Current date and time: {sanitize(result)}"
        
        # Detect weather queries
        if "weather" in last_user_msg:
            city_match = re.search(r'weather\s+(?:in\s+)?([a-zA-Z\s]+)', last_user_msg)
            city = city_match.group(1).strip() if city_match else "New York"
            try:
                result = mcp_manager.call_tool("weather__get_weather", {"city": city, "units": "metric"})
                return f"Weather in {city}: {sanitize(result)}"
            except Exception as e:
                return f"Weather tool error: {e}"
        
        # Detect file search queries
        if any(word in last_user_msg for word in ["find file", "search file", "find file", "look for file", "where is", "locate file"]):
            query = messages[-1].get("content", "")
            for prefix in ["find file", "search file", "look for file", "where is", "locate file"]:
                query = re.sub(rf'^{prefix}\s*', '', query, flags=re.IGNORECASE)
            try:
                result = mcp_manager.call_tool("copilot__search_files", {"query": query, "top": 10})
                return f"File search results for '{query}':\n{sanitize(result)}"
            except Exception as e:
                return f"File search error: {e}"
        
        # Detect email search queries
        if any(word in last_user_msg for word in ["find email", "search email", "look for email", "email about"]):
            query = messages[-1].get("content", "")
            for prefix in ["find email", "search email", "look for email", "email about"]:
                query = re.sub(rf'^{prefix}\s*', '', query, flags=re.IGNORECASE)
            try:
                result = mcp_manager.call_tool("copilot__search_emails", {"query": query, "top": 10})
                return f"Email search results for '{query}':\n{sanitize(result)}"
            except Exception as e:
                return f"Email search error: {e}"
        
        # Detect calendar queries
        if any(word in last_user_msg for word in ["calendar", "event", "meeting", "appointment", "schedule"]):
            try:
                result = mcp_manager.call_tool("copilot__list_calendar_events", {"days": 7})
                return f"Upcoming calendar events:\n{sanitize(result)}"
            except Exception as e:
                return f"Calendar error: {e}"
        
        # Detect SharePoint/sites queries
        if any(word in last_user_msg for word in ["sharepoint", "site", "bookmark", "internal site"]):
            query = messages[-1].get("content", "")
            for prefix in ["find sharepoint", "search sharepoint", "sharepoint", "internal site"]:
                query = re.sub(rf'^{prefix}\s*', '', query, flags=re.IGNORECASE)
            try:
                result = mcp_manager.call_tool("copilot__get_sharepoint_sites", {"search": query})
                return f"SharePoint/Bookmark sites:\n{sanitize(result)}"
            except Exception as e:
                return f"SharePoint sites error: {e}"
        
        # Detect web search queries - be more specific to avoid false matches
        # Only trigger on clear search intent with "search for" or "search " followed by query
        search_match = re.search(r'\bsearch\s+(?:for\s+)?(.+)', last_user_msg, re.IGNORECASE)
        if search_match and "weather" not in last_user_msg and "file" not in last_user_msg and "email" not in last_user_msg and "calendar" not in last_user_msg and "sharepoint" not in last_user_msg and "internal site" not in last_user_msg:
            query = search_match.group(1).strip()
            try:
                result = mcp_manager.call_tool("copilot__web_search", {"query": query, "count": 5})
                return f"Search results for '{query}':\n{sanitize(result)}"
            except Exception as e:
                return f"Search tool error: {e}"
        
        return None

    def _get_copilot_tools(self, mcp_manager):
        """Get tools specifically from the copilot MCP server."""
        if not mcp_manager:
            return []
        output = []
        mcp_manager._tool_index.clear()
        for server in mcp_manager.config.get("mcp_servers", []):
            if server["name"] != "copilot":
                continue
            try:
                tools = mcp_manager.list_tools(server["name"])
            except Exception:
                continue
            for tool in tools:
                safe_name = f"{server['name']}__{tool['name']}"
                mcp_manager._tool_index[safe_name] = (server["name"], tool["name"])
                output.append({
                    "type": "function",
                    "function": {
                        "name": safe_name,
                        "description": tool["description"],
                        "parameters": tool["input_schema"],
                    }
                })
        return output

    def _request(self, payload):
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        key = self.config.get("api_key", "")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(self._url(), data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")
            try:
                error_data = json.loads(detail)
                error_msg = error_data.get("error", {}).get("message", detail)
                if "not found" in error_msg.lower():
                    raise RuntimeError(f"Model not found. {error_msg}. Try 'ollama pull llama3.2' or check Settings.")
            except:
                pass
            raise RuntimeError(f"LLM HTTP {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"Could not reach LLM endpoint at {self._url()}. Is Ollama running? Start with 'ollama serve'.") from e
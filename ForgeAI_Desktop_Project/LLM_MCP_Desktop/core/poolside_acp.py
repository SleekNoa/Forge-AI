import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path


class PoolsideClient:
    """Poolside ACP (Agent Client Protocol) client using subprocess to run pool CLI over stdio.

    Protocol: JSON-RPC 2.0 messages over stdin/stdout (one JSON object per line).

    Flow:
      1. initialize  — handshake, gets agent capabilities
      2. session/list — list available sessions
      3. session/load — load a specific session (requires sessionId + cwd + mcpServers)
      4. session/prompt — send a prompt, receive streamed session/update messages + final response

    The session/prompt response is JSON-RPC 2.0 with:
      - result.stopReason == "end_turn"  → complete
      - result.stopReason == "tool_use"  → tool calls in the update messages

    Tool calls come as session/update messages with:
      update._meta.tool_name  → tool name
      update.kind == "execute" → tool execution request
      update.rawInput         → tool args
    """

    # Timeout for reading responses (seconds)
    READ_TIMEOUT = 5
    # Timeout for initial process startup (seconds)
    INIT_TIMEOUT = 3
    # Timeout for session load (seconds)
    SESSION_LOAD_TIMEOUT = 3

    def __init__(self, config):
        self.config = config
        self._process = None
        self._lock = threading.Lock()
        self._initialized = False
        self._session_id = None
        self._session_cwd = None
        self._process_cwd = None
        self._read_thread = None
        self._response_queue = None
        self._stderr_output = []
        self._stop_flag = False

    def _get_auth_token(self):
        """Get the ACP auth token from config or from pool settings.yaml."""
        token = self.config.get("api_key", "")
        if not token:
            settings_path = Path.home() / ".config" / "poolside" / "settings.yaml"
            if settings_path.exists():
                try:
                    import yaml
                    with open(settings_path) as f:
                        settings = yaml.safe_load(f)
                    env = settings.get('agent_servers', {}).get('Poolside', {}).get('env', {})
                    token = env.get('ACP_AUTH_TOKEN', '')
                except Exception:
                    pass
        return token

    def _ensure_process(self, cwd=None):
        """Start pool CLI if not already running.

        If cwd differs from the currently running process's cwd, the process
        is restarted so that session/load can find sessions created in that
        directory (Pool ACP matches sessions by sessionId + cwd).
        """
        # Normalize cwd for comparison
        def norm(p):
            return os.path.normcase(os.path.normpath(p)) if p else None
        
        # If process is running and cwd matches, reuse it
        if self._process is not None and self._process.poll() is None:
            if cwd is None or norm(cwd) == norm(self._process_cwd):
                return True
            # Cwd differs — need to restart
            self.close()
            # Wait for reader thread to fully stop
            time.sleep(0.5)

        with self._lock:
            # Double-check after acquiring lock
            if self._process is not None and self._process.poll() is None:
                if cwd is None or norm(cwd) == norm(self._process_cwd):
                    return True
                self.close()
                time.sleep(0.5)

            if cwd is None:
                cwd = str(Path.cwd())
            
            # Normalize cwd for consistency
            cwd = os.path.normpath(cwd)

            env = os.environ.copy()
            env["ACP_API_URL"] = self.config.get("base_url", "https://poolside-col-web.xeta.rtx.com")
            env["ACP_AUTH_TOKEN"] = self._get_auth_token()

            try:
                self._process = subprocess.Popen(
                    ["pool", "acp"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                    cwd=cwd
                )
                self._process_cwd = cwd
                time.sleep(0.5)  # Wait for process to initialize
                if self._process.poll() is not None:
                    stderr = self._process.stderr.read() if self._process.stderr else ""
                    print(f"Pool ACP process exited immediately: {stderr}", file=sys.stderr)
                    return False
                # Start the response reader thread
                self._response_queue = []
                self._stop_flag = False
                self._stderr_output = []
                self._read_thread = threading.Thread(target=self._reader_loop, daemon=True)
                self._read_thread.start()
                # Reset initialization state since we restarted
                self._initialized = False
                self._session_id = None
                return True
            except FileNotFoundError:
                print("Pool CLI not found. Install from https://poolside.com", file=sys.stderr)
                return False
            except Exception as e:
                print(f"Error starting pool ACP: {e}", file=sys.stderr)
                return False

    def _reader_loop(self):
        """Background thread that reads JSON-RPC messages from stdout and queues them."""
        try:
            while not self._stop_flag and self._process and self._process.poll() is None:
                try:
                    line = self._process.stdout.readline()
                except (IOError, OSError, ValueError):
                    break
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    self._response_queue.append(msg)
                except json.JSONDecodeError:
                    pass
        except Exception:
            pass
        # Read any remaining stderr
        try:
            if self._process and self._process.stderr:
                err = self._process.stderr.read()
                if err:
                    self._stderr_output.append(err)
        except Exception:
            pass

    def _send_message(self, msg):
        """Send a JSON-RPC 2.0 message to the pool process."""
        try:
            self._process.stdin.write(json.dumps(msg) + "\n")
            self._process.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            print(f"Error sending message to pool ACP: {e}", file=sys.stderr)
            return False
        return True

    def _read_json_response(self, msg_id, timeout=READ_TIMEOUT):
        """Read the JSON-RPC response matching msg_id, collecting streamed session/update messages.

        Returns a dict: {"response": <final jsonrpc response>, "updates": [<session/update messages>]}
        """
        start = time.time()
        response = None
        updates = []

        while time.time() - start < timeout:
            if self._response_queue:
                msg = self._response_queue.pop(0)
                if msg.get("id") == msg_id and "result" in msg:
                    response = msg
                    break
                elif msg.get("method") == "session/update":
                    updates.append(msg)
                elif msg.get("error"):
                    # Some error responses include the id
                    if msg.get("id") == msg_id:
                        response = msg
                        break
            else:
                # Check if process died
                if self._process and self._process.poll() is not None:
                    # Process exited, drain remaining queue
                    break
                time.sleep(0.05)

        # After getting response (or timeout), collect any remaining updates for a bit
        if response:
            drain_start = time.time()
            while time.time() - drain_start < 3:
                if self._response_queue:
                    msg = self._response_queue.pop(0)
                    if msg.get("method") == "session/update":
                        updates.append(msg)
                else:
                    time.sleep(0.05)

        return {"response": response, "updates": updates}

    def _initialize(self):
        """Send the ACP initialize handshake (JSON-RPC 2.0)."""
        if self._initialized:
            return True

        init_msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": 1,
                "capabilities": {
                    "roots": {"listChanged": True},
                    "sampling": {"listChanged": True},
                    "tools": {}
                },
                "clientInfo": {
                    "name": "forge-ai",
                    "version": "1.0.0"
                }
            }
        }

        if not self._send_message(init_msg):
            return False

        result = self._read_json_response(1, timeout=self.INIT_TIMEOUT)
        resp = result["response"]

        if resp is None:
            print("Pool ACP: no response to initialize", file=sys.stderr)
            return False

        if "error" in resp:
            print(f"Pool ACP: initialize error: {resp['error']}", file=sys.stderr)
            return False

        # Initialize succeeded — the server supports sessions
        self._initialized = True
        return True

    def _load_session(self):
        """List sessions and load one to establish a working session ID."""
        # Step 1: session/list to find available sessions
        list_msg = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "session/list",
            "params": {}
        }

        if not self._send_message(list_msg):
            return None

        result = self._read_json_response(2, timeout=self.SESSION_LOAD_TIMEOUT)
        resp = result["response"]

        if resp is None or "result" not in resp:
            print(f"Pool ACP: session/list failed: {resp}", file=sys.stderr)
            return None

        sessions = resp["result"].get("sessions", [])
        if not sessions:
            print("Pool ACP: no sessions available", file=sys.stderr)
            return None

        # Find the most recent session from the Forge_AI directory, or just use the first one
        session_id = None
        for s in sessions:
            if "Forge_AI" in s.get("cwd", ""):
                session_id = s["sessionId"]
                self._session_cwd = s["cwd"]
                break
        if not session_id:
            session_id = sessions[0]["sessionId"]
            self._session_cwd = sessions[0].get("cwd", str(Path.cwd()))

        if not session_id:
            print("Pool ACP: no session ID found", file=sys.stderr)
            return None

        # Restart the process with the session's original cwd so session/load can find it
        # Pool ACP matches sessions by sessionId + cwd, so we must run from the session's cwd
        if not self._ensure_process(cwd=self._session_cwd):
            print("Pool ACP: failed to restart process with session cwd", file=sys.stderr)
            return None

        # Re-initialize since we restarted the process
        if not self._initialize():
            print("Pool ACP: failed to re-initialize after restart", file=sys.stderr)
            return None

        # Step 2: session/load to activate the session
        load_msg = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/load",
            "params": {
                "mcpServers": [],
                "sessionId": session_id,
                "cwd": self._session_cwd
            }
        }

        if not self._send_message(load_msg):
            return None

        result = self._read_json_response(3, timeout=self.SESSION_LOAD_TIMEOUT)
        resp = result["response"]

        if resp is None:
            print("Pool ACP: session/load timed out", file=sys.stderr)
            return session_id  # Try with the ID anyway, in case it loaded

        if "error" in resp:
            print(f"Pool ACP: session/load error: {resp['error']}", file=sys.stderr)
            # Still return the session ID — load may have partially worked

        self._session_id = session_id
        return session_id

    def chat(self, history, mcp_manager=None):
        """Send a chat message to Poolside ACP and get the response.

        Args:
            history: List of message dicts with 'role' and 'content' keys
            mcp_manager: Optional MCPManager instance (may be None)

        Returns:
            String response from the agent
        """
        # Use the original cwd where sessions were created
        original_cwd = "C:\\Users\\E40057804\\Downloads\\Forge_AI"
        
        if not self._ensure_process(cwd=original_cwd):
            return "Poolside CLI not found. Please install pool from https://poolside.com"

        # Initialize the ACP session if not yet done
        if not self._initialized:
            if not self._initialize():
                return "Unable to initialize Poolside ACP session. Please ensure you are logged in with `pool login`."

        # Load a session if we don't have one
        if not self._session_id:
            self._session_id = self._load_session()
            if not self._session_id:
                return "Unable to load a Poolside session. Start a session in the Poolside app first."

        # Build the prompt from history (system + user messages)
        messages = [{"role": "system", "content": self.config.get("system_prompt", "")}]
        messages += [{"role": m["role"], "content": m["content"]} for m in history]

        # Combine all messages into a single prompt string
        prompt_parts = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            if role == "system":
                prompt_parts.append(content)
            elif role == "user":
                prompt_parts.append(content)
        prompt_text = "\n\n".join(prompt_parts)

        # Build the JSON-RPC 2.0 session/prompt message
        prompt_request = {
            "jsonrpc": "2.0",
            "id": 100,
            "method": "session/prompt",
            "params": {
                "prompt": [{"text": prompt_text, "type": "text"}],
                "sessionId": self._session_id,
                "model": self.config.get("model", "default")
            }
        }

        try:
            if not self._send_message(prompt_request):
                return "Failed to send message to Poolside ACP."

            # Read response with timeout
            result = self._read_json_response(100, timeout=self.READ_TIMEOUT)
            resp = result["response"]
            updates = result["updates"]

            if resp is None:
                return "Poolside ACP timeout - no response received within timeout. The agent may be processing a complex query."

            if "error" in resp:
                error_data = resp["error"]
                error_msg = error_data.get("message", str(error_data))
                # Return the error but don't hang
                return f"Poolside ACP error: {error_msg}"

            # Extract text content from session/update messages
            text_parts = []
            for update_msg in updates:
                update = update_msg.get("params", {}).get("update", {})
                content = update.get("content")
                if content:
                    if isinstance(content, list):
                        for item in content:
                            if isinstance(item, dict) and "text" in item:
                                text_parts.append(item["text"])
                            elif isinstance(item, str):
                                text_parts.append(item)
                    elif isinstance(content, str):
                        text_parts.append(content)

            if text_parts:
                return "".join(text_parts).strip()

            # If no text from updates, check the response result
            result_data = resp.get("result", {})
            if result_data:
                stop_reason = result_data.get("stopReason", "")
                if stop_reason == "end_turn":
                    return "Response received but no text content extracted."
                elif stop_reason == "tool_use":
                    return "Agent is requesting tool use (MCP tool calling not yet supported via ACP)."

            return "No response content received from Poolside ACP."

        except Exception as e:
            return f"Error communicating with Poolside: {e}"

    def close(self):
        """Close the pool process."""
        self._stop_flag = True
        if self._process:
            # Drain any remaining stdout before terminating
            try:
                self._process.stdout.read()
            except Exception:
                pass
            try:
                self._send_message({"jsonrpc": "2.0", "id": 999, "method": "shutdown", "params": {}})
            except Exception:
                pass
            try:
                self._process.terminate()
                self._process.wait(timeout=5)
            except Exception:
                try:
                    self._process.kill()
                    self._process.wait(timeout=2)
                except Exception:
                    pass
            self._process = None
        self._initialized = False
        self._session_id = None
        self._response_queue = []

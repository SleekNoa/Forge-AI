import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
import speech_recognition as sr

from core.config import load_config, save_config
from core.db import Database
from core.llm import APIClient
from core.poolside_acp import PoolsideClient
from core.mcp_manager import MCPManager

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Agent Desktop")
        self.root.geometry("1280x850")
        self.root.minsize(1000, 650)

        self.config = load_config(APP_DIR / "config.json")
        self.db = Database(DATA_DIR / "agent.db")
        self.client = APIClient(self.config)
        self.poolside = None
        self.mcp = MCPManager(self.config)
        self.current_conversation = None
        
        # Agent tracking
        self.current_agent = "general"
        self.agents = {
            "general": {"name": "General Assistant", "description": "Handles general tasks"},
            "coder": {"name": "Coder", "description": "Writes code and scripts"},
            "researcher": {"name": "Researcher", "description": "Explores codebases and searches"},
            "tester": {"name": "Tester", "description": "Runs tests and validates"},
            "systems-engineer": {"name": "Systems Engineer", "description": "Reviews code for production"},
            "copilot": {"name": "Copilot", "description": "Web search, file search, calendar - real data, no Microsoft auth needed", "instructions": "You are Copilot, providing Copilot-like capabilities using real data sources. Web search uses DuckDuckGo, file search uses local filesystem, email search finds local .eml/.msg files, calendar reads .ics files, and sites are extracted from browser bookmarks. No Microsoft authentication is required."}
        }

        self._build_style()
        self._build_ui()
        self._load_conversations()

    def _build_style(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Sidebar.TFrame", background="#171923")
        style.configure("Sidebar.TButton", padding=8, anchor="w")
        style.configure("Title.TLabel", font=("Segoe UI", 14, "bold"))
        style.configure("Small.TLabel", font=("Segoe UI", 9))
        style.configure("Agent.TLabel", font=("Segoe UI", 10, "bold"), foreground="#4a90d9")
        style.configure("Thought.TFrame", background="#1a1c29")
        style.configure("Tool.TLabel", background="#2d3748", foreground="#a0aec0", font=("Segoe UI", 9))

    def _build_ui(self):
        outer = ttk.Frame(self.root)
        outer.pack(fill="both", expand=True)

        # Sidebar
        sidebar = tk.Frame(outer, bg="#171923", width=260)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        tk.Label(sidebar, text="AGENT DESKTOP", fg="white", bg="#171923",
                 font=("Segoe UI", 18, "bold")).pack(anchor="w", padx=16, pady=(20, 12))

        tk.Button(sidebar, text="+  New chat", command=self.new_chat,
                  bg="#2d3748", fg="white", relief="flat", anchor="w",
                  padx=12, pady=10, font=("Segoe UI", 10)).pack(fill="x", padx=10, pady=4)

        tk.Label(sidebar, text="CONVERSATIONS", fg="#a0aec0", bg="#171923",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(18, 5))

        self.chat_list = tk.Listbox(sidebar, bg="#171923", fg="#e2e8f0",
                                    selectbackground="#2d3748", borderwidth=0,
                                    highlightthickness=0, activestyle="none",
                                    font=("Segoe UI", 10))
        self.chat_list.pack(fill="both", expand=True, padx=8)
        self.chat_list.bind("<<ListboxSelect>>", self.open_selected_chat)
        self.chat_list.bind("<Button-3>", self._show_chat_context_menu)

        # Agent selector
        agent_frame = tk.Frame(sidebar, bg="#171923")
        agent_frame.pack(fill="x", padx=10, pady=12)
        tk.Label(agent_frame, text="ACTIVE AGENT", fg="#a0aec0", bg="#171923",
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(0, 5))
        
        self.agent_var = tk.StringVar(value="general")
        agent_menu = ttk.OptionMenu(agent_frame, self.agent_var, "general", *self.agents.keys(),
                                   command=self._change_agent)
        agent_menu.pack(fill="x")
        self.agent_desc = tk.Label(agent_frame, text=self.agents["general"]["description"],
                                    fg="#718096", bg="#171923", font=("Segoe UI", 8))
        self.agent_desc.pack(anchor="w", pady=(4, 0))

        bottom = tk.Frame(sidebar, bg="#171923")
        bottom.pack(fill="x", padx=10, pady=10)
        tk.Button(bottom, text="MCP Library", command=self.show_mcp,
                  bg="#2d3748", fg="white", relief="flat", font=("Segoe UI", 9)).pack(fill="x", pady=3)
        tk.Button(bottom, text="Settings", command=self.show_settings,
                  bg="#2d3748", fg="white", relief="flat", font=("Segoe UI", 9)).pack(fill="x", pady=3)
        tk.Button(bottom, text="Create Skill", command=self.create_skill,
                  bg="#2d3748", fg="white", relief="flat", font=("Segoe UI", 9)).pack(fill="x", pady=3)

        # Main content
        main = ttk.Frame(outer, padding=14)
        main.pack(side="left", fill="both", expand=True)

        header = ttk.Frame(main)
        header.pack(fill="x", pady=(0, 8))
        self.title_label = ttk.Label(header, text="New conversation", style="Title.TLabel")
        self.title_label.pack(side="left")
        self.status = ttk.Label(header, text="Ready", style="Small.TLabel")
        self.status.pack(side="right")

        # Message area
        self.messages = tk.Text(main, wrap="word", state="disabled",
                                font=("Segoe UI", 11), padx=16, pady=12,
                                relief="flat", bg="#f7fafc")
        self.messages.pack(fill="both", expand=True)

        # Tool/Thought process panel
        self.tool_frame = tk.Frame(main, bg="#1a1c29", height=120)
        self.tool_frame.pack(fill="x", pady=(5, 0))
        self.tool_frame.pack_forget()

        tool_header = tk.Frame(self.tool_frame, bg="#2d3748")
        tool_header.pack(fill="x")
        tk.Label(tool_header, text="Tool Activity & Agent Steps", bg="#2d3748",
                 fg="#e2e8f0", font=("Segoe UI", 9, "bold")).pack(side="left", padx=10, pady=5)
        self.tool_toggle = tk.Button(tool_header, text="-", bg="#4a5568",
                                    fg="white", relief="flat", width=3,
                                    command=self._toggle_tool_panel)
        self.tool_toggle.pack(side="right", padx=5)

        self.tool_text = tk.Text(self.tool_frame, wrap="word", state="disabled",
                                  font=("Consolas", 9), padx=10, pady=8,
                                  relief="flat", bg="#1a1c29", fg="#e0e0e0",
                                  height=6)
        self.tool_text.pack(fill="both", expand=True, padx=5, pady=5)

        # Composer
        composer = ttk.Frame(main)
        composer.pack(fill="x", pady=(10, 0))
        self.input_box = tk.Text(composer, height=4, wrap="word", font=("Segoe UI", 10))
        self.input_box.pack(side="left", fill="both", expand=True)
        self.input_box.bind("<Control-Return>", lambda e: self.send_message())

        send_btn = ttk.Button(composer, text="Send  Ctrl+Enter", command=self.send_message)
        send_btn.pack(side="right", padx=(8, 0), fill="y")

        # Toolbar for attachments and voice
        toolbar = tk.Frame(main, bg="#edf2f7")
        toolbar.pack(fill="x", pady=(5, 0))
        tk.Button(toolbar, text="📎 Attach Image", command=self.attach_image,
                  bg="#e2e8f0", relief="flat", font=("Segoe UI", 9)).pack(side="left", padx=5)
        self.voice_btn = tk.Button(toolbar, text="🎤 Voice Input", command=self.voice_input,
                  bg="#4a90d9", fg="white", relief="flat", font=("Segoe UI", 9))
        self.voice_btn.pack(side="left", padx=5)
        self.voice_status = tk.Label(toolbar, text="", bg="#edf2f7", fg="#4a90d9", font=("Segoe UI", 8))
        self.voice_status.pack(side="left", padx=5)

        self.new_chat()

    def _change_agent(self, agent_name):
        self.current_agent = agent_name
        self.agent_desc.config(text=self.agents[agent_name]["description"])
        self._show_tool_activity(f"Switched to agent: {self.agents[agent_name]['name']}")

    def _show_tool_activity(self, text):
        self.tool_frame.pack(fill="x", pady=(5, 0))
        self.tool_toggle.config(text="-")
        self.tool_text.config(state="normal")
        self.tool_text.delete("1.0", tk.END)
        self.tool_text.insert(tk.END, text)
        self.tool_text.config(state="disabled")

    def _toggle_tool_panel(self):
        if self.tool_frame.winfo_ismapped():
            self.tool_frame.pack_forget()
            self.tool_toggle.config(text="+")
        else:
            self.tool_frame.pack(fill="x", pady=(5, 0))
            self.tool_toggle.config(text="-")

    def attach_image(self):
        file_path = filedialog.askopenfilename(
            title="Select Image",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.gif *.bmp")]
        )
        if file_path:
            path = Path(file_path)
            # Store attachment info
            if not hasattr(self, 'attachments'):
                self.attachments = []
            self.attachments.append({
                "path": str(path),
                "name": path.name,
                "type": "image"
            })
            self.input_box.insert(tk.END, f"\n[Image attached: {path.name}]")
            self._show_tool_activity(json.dumps({
                "action": "image_attached",
                "filename": path.name,
                "size": path.stat().st_size if path.exists() else 0
            }, indent=2))

    def voice_input(self):
        """Capture audio from microphone and convert to text."""
        self.voice_status.config(text="Listening...")
        self.voice_btn.config(state="disabled")
        
        def listen():
            recognizer = sr.Recognizer()
            try:
                with sr.Microphone() as source:
                    recognizer.adjust_for_ambient_noise(source, duration=1)
                    audio = recognizer.listen(source, timeout=5, phrase_time_limit=10)
                
                # Use Google Web Speech API (free, no key required)
                text = recognizer.recognize_google(audio)
                self.root.after(0, lambda: self._voice_success(text))
            except sr.WaitTimeoutError:
                self.root.after(0, lambda: self._voice_error("No speech detected. Try again."))
            except sr.UnknownValueError:
                self.root.after(0, lambda: self._voice_error("Could not understand audio. Try again."))
            except sr.RequestError as e:
                self.root.after(0, lambda: self._voice_error(f"Speech service error: {e}"))
            except Exception as e:
                self.root.after(0, lambda: self._voice_error(f"Error: {e}"))
        
        threading.Thread(target=listen, daemon=True).start()

    def _voice_success(self, text):
        self.voice_status.config(text="")
        self.voice_btn.config(state="normal")
        self.input_box.delete("1.0", tk.END)
        self.input_box.insert(tk.END, text)
        self._show_tool_activity(json.dumps({"action": "voice_input", "text": text}, indent=2))

    def _voice_error(self, message):
        self.voice_status.config(text="")
        self.voice_btn.config(state="normal")
        messagebox.showwarning("Voice Input", message)

    def create_skill(self):
        """Create a new skill by prompting the agent."""
        prompt = simpledialog.askstring("Create Skill", 
            "Describe what this skill should do:\n(e.g., 'Summarize code files', 'Translate text', 'Generate ASCII art')")
        if not prompt:
            return
        
        # Store as a custom agent
        skill_name = simpledialog.askstring("Skill Name", "Enter a name for this skill:")
        if skill_name:
            self.agents[skill_name] = {
                "name": skill_name,
                "description": prompt,
                "instructions": prompt
            }
            self.agent_var.set(skill_name)
            self._change_agent(skill_name)
            messagebox.showinfo("Skill Created", f"Skill '{skill_name}' created! It will respond based on your description.")

    def _load_conversations(self):
        self.chat_list.delete(0, tk.END)
        for row in self.db.list_conversations():
            self.chat_list.insert(tk.END, row["title"])

    def _show_chat_context_menu(self, event):
        index = self.chat_list.nearest(event.y)
        if index >= 0:
            self.chat_list.selection_set(index)
            self.chat_list.activate(index)

        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Delete conversation", command=self._delete_selected_chat)
        menu.add_separator()
        menu.add_command(label="Cancel", command=lambda: None)
        menu.tk_popup(event.x_root, event.y_root)

    def _delete_selected_chat(self):
        selection = self.chat_list.curselection()
        if not selection:
            return
        rows = self.db.list_conversations()
        if selection[0] >= len(rows):
            return

        row = rows[selection[0]]
        cid = row["id"]
        title = row["title"]

        if messagebox.askyesno("Delete conversation", f"Delete '{title}'? This cannot be undone."):
            self.db.delete_conversation(cid)
            if self.current_conversation == cid:
                self.new_chat()
            else:
                self._load_conversations()
                self.status.config(text="Ready")

    def new_chat(self):
        cid = str(uuid.uuid4())
        self.db.create_conversation(cid, "New conversation")
        self.current_conversation = cid
        self.title_label.config(text="New conversation")
        self._render_messages([])
        self._load_conversations()

    def open_selected_chat(self, _event=None):
        selection = self.chat_list.curselection()
        if not selection:
            return
        rows = self.db.list_conversations()
        if selection[0] >= len(rows):
            return
        cid = rows[selection[0]]["id"]
        self.current_conversation = cid
        row = rows[selection[0]]
        self.title_label.config(text=row["title"])
        self._render_messages(self.db.get_messages(cid))

    def _render_messages(self, messages):
        self.messages.config(state="normal")
        self.messages.delete("1.0", tk.END)
        for m in messages:
            speaker = "You" if m["role"] == "user" else "Agent"
            self.messages.insert(tk.END, f"{speaker}\n", "speaker")
            self.messages.insert(tk.END, m["content"] + "\n\n")
        self.messages.tag_config("speaker", font=("Segoe UI", 9, "bold"))
        self.messages.config(state="disabled")
        self.messages.see(tk.END)

    def send_message(self):
        text = self.input_box.get("1.0", tk.END).strip()
        if not text and not hasattr(self, 'attachments'):
            return
        
        # Handle attachments
        attachments_info = []
        if hasattr(self, 'attachments') and self.attachments:
            for att in self.attachments:
                attachments_info.append(f"[Attachment: {att['name']}]")
            self.attachments = []
        
        full_text = text + ("\n" + "\n".join(attachments_info) if attachments_info else "")
        self.input_box.delete("1.0", tk.END)
        
        self.db.add_message(self.current_conversation, "user", full_text)
        self._render_messages(self.db.get_messages(self.current_conversation))
        self.status.config(text="Thinking...")
        
        # Include attachments in thought process
        thought_data = {
            "step": "User input received",
            "agent": self.current_agent,
            "input": text[:80] + "..." if len(text) > 80 else text,
            "attachments": [a['name'] for a in attachments_info] if attachments_info else []
        }
        self._show_tool_activity(json.dumps(thought_data, indent=2))
        
        threading.Thread(target=self._agent_worker, args=(text, attachments_info,), daemon=True).start()

    def _agent_worker(self, text, attachments_info=None):
        try:
            if attachments_info:
                # For Ollama, we can't actually process images, but we acknowledge them
                attachment_note = f"\n\n(Note: I received {len(attachments_info)} image attachment(s) but cannot process them visually. Please describe what you'd like me to know about the image.)"
                text = text + attachment_note
            
            history = self.db.get_messages(self.current_conversation)
            
            # Build agent-specific system prompt
            agent_info = self.agents.get(self.current_agent, self.agents["general"])
            system_prompt = self.config.get("system_prompt", "")
            if agent_info.get("instructions"):
                system_prompt = f"{system_prompt}\n\nYou are the {agent_info['name']} agent. {agent_info['instructions']}"
            
            # Show processing step
            self.root.after(0, lambda: self._show_tool_activity(json.dumps({
                "step": "Building request",
                "agent": agent_info["name"],
                "system_prompt": system_prompt[:100] + "...",
                "tools_available": len(self.mcp.openai_tools()) if self.mcp else 0
            }, indent=2)))
            
            # Check endpoint type and agent
            base_url = self.config.get("base_url", "")
            
            # All agents use the API client with MCP tools
            # Copilot agent uses the copilot MCP server tools
            # Other agents use all available MCP tools
            result = self.client.chat(history, self.mcp, agent_name=self.current_agent)
            
            self.db.add_message(self.current_conversation, "assistant", result)
            if self.db.conversation_title(self.current_conversation) == "New conversation":
                title = text[:42].strip() or "Conversation"
                self.db.rename_conversation(self.current_conversation, title)
            
            # Show completion with token usage
            token_usage = getattr(self.client, 'last_token_usage', {})
            self.root.after(0, lambda: self._show_tool_activity(json.dumps({
                "step": "Response complete",
                "agent": agent_info["name"],
                "response_length": len(result),
                "token_usage": token_usage,
                "tools_used": "direct tool call" if token_usage.get("tool_used") else "none (Ollama mode)" if "127.0.0.1:11434" in base_url else "check if tools were called"
            }, indent=2)))
            
            self.root.after(0, self._finish_response)
        except Exception as exc:
            error_msg = str(exc)
            self.root.after(0, lambda msg=error_msg: self._error(msg))

    def _finish_response(self):
        self._render_messages(self.db.get_messages(self.current_conversation))
        self._load_conversations()
        self.status.config(text="Ready")

    def _error(self, message):
        self.status.config(text="Error")
        self._show_tool_activity(json.dumps({"error": message}, indent=2))
        messagebox.showerror("Agent error", message)

    def show_settings(self):
        win = tk.Toplevel(self.root)
        win.title("Endpoint Settings")
        win.geometry("580x420")
        win.transient(self.root)

        fields = [
            ("Base URL", "base_url", "e.g., http://127.0.0.1:11434/v1 or https://api.openai.com/v1"),
            ("Model", "model", "e.g., llama3.2 or gpt-4"),
            ("API key", "api_key", "Your API key (optional for Ollama)"),
            ("System prompt", "system_prompt", ""),
        ]
        entries = {}
        for i, (label, key, hint) in enumerate(fields):
            ttk.Label(win, text=label).grid(row=i*2, column=0, sticky="w", padx=15, pady=(12, 0))
            if hint and key != "system_prompt":
                ttk.Label(win, text=hint, style="Small.TLabel").grid(row=i*2+1, column=0, sticky="w", padx=15)
            if key == "system_prompt":
                e = tk.Text(win, height=4, width=50)
                e.insert("1.0", self.config.get(key, ""))
                e.grid(row=i*2, column=1, padx=15, pady=(12, 0), rowspan=2)
            else:
                e = ttk.Entry(win, width=50, show="*" if key == "api_key" else "")
                e.insert(0, self.config.get(key, ""))
                e.grid(row=i*2, column=1, padx=15, pady=(12, 0))
            entries[key] = e

        def save():
            for key, widget in entries.items():
                value = widget.get("1.0", tk.END).strip() if isinstance(widget, tk.Text) else widget.get()
                self.config[key] = value
            save_config(self.config, APP_DIR / "config.json")
            self.client.config = self.config
            if self.poolside is not None:
                self.poolside.config = self.config
            win.destroy()

        ttk.Button(win, text="Save", command=save).grid(row=9, column=1, sticky="e", padx=15, pady=20)

    def show_mcp(self):
        win = tk.Toplevel(self.root)
        win.title("MCP Server Library")
        win.geometry("900x650")
        win.transient(self.root)

        # Header with explanation
        header = ttk.Frame(win)
        header.pack(fill="x", padx=15, pady=12)
        ttk.Label(header, text="MCP Servers & Tools", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="MCP = Model Context Protocol - adds capabilities to the agent",
                  style="Small.TLabel").pack(side="right")

        # Paned window for servers and tools
        paned = ttk.PanedWindow(win, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=10, pady=10)

        # Left: Server list with details
        left_frame = ttk.Frame(paned)
        ttk.Label(left_frame, text="Configured Servers", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 5))
        
        self.mcp_tree = ttk.Treeview(left_frame, columns=("transport", "target"), show="headings", height=12)
        self.mcp_tree.heading("transport", text="Transport")
        self.mcp_tree.heading("target", text="Target/Command")
        self.mcp_tree.pack(fill="both", expand=True)
        self.mcp_tree.bind("<<TreeviewSelect>>", lambda e: self._on_mcp_select())

        # Server details panel
        detail_frame = tk.Frame(left_frame, bg="#f7fafc", relief="sunken", height=100)
        detail_frame.pack(fill="x", pady=8)
        detail_frame.pack_propagate(False)
        self.server_detail = tk.Label(detail_frame, text="Select a server to see details", 
                                     bg="#f7fafc", justify="left", anchor="nw", font=("Segoe UI", 9))
        self.server_detail.pack(fill="both", expand=True, padx=10, pady=8)

        # Right: Tools display
        right_frame = ttk.Frame(paned)
        ttk.Label(right_frame, text="Available Tools", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 5))
        self.mcp_tools_text = tk.Text(right_frame, wrap="word", font=("Consolas", 9), state="disabled", bg="#1a202c", fg="#e2e8f0")
        self.mcp_tools_text.pack(fill="both", expand=True)

        paned.add(left_frame, weight=1)
        paned.add(right_frame, weight=1)

        # Populate servers
        servers = self.config.get("mcp_servers", [])
        for s in servers:
            target = s.get("url", "") if s.get("transport") == "http" else s.get("command", "")
            self.mcp_tree.insert("", "end", iid=s["name"], values=(s.get("transport", "stdio"), target))

        # Controls with better descriptions
        controls = ttk.Frame(win)
        controls.pack(fill="x", padx=15, pady=12)

        ttk.Label(controls, text="Add a new MCP server:", font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 5))
        
        def add_server():
            add_win = tk.Toplevel(win)
            add_win.title("Add MCP Server")
            add_win.geometry("480x320")
            
            tk.Label(add_win, text="Server Name:\n(Unique identifier)", justify="left").grid(row=0, column=0, sticky="w", padx=15, pady=5)
            name_entry = ttk.Entry(add_win, width=40)
            name_entry.grid(row=0, column=1, padx=15, pady=5)
            name_entry.insert(0, "my-server")

            tk.Label(add_win, text="Transport:\nhttp or stdio", justify="left").grid(row=1, column=0, sticky="w", padx=15, pady=5)
            transport_var = tk.StringVar(value="http")
            transport_menu = ttk.OptionMenu(add_win, transport_var, "http", "http", "stdio")
            transport_menu.grid(row=1, column=1, padx=15, pady=5, sticky="w")

            tk.Label(add_win, text="URL (for HTTP):\nFull URL to MCP HTTP endpoint", justify="left").grid(row=2, column=0, sticky="w", padx=15, pady=5)
            url_entry = ttk.Entry(add_win, width=40)
            url_entry.grid(row=2, column=1, padx=15, pady=5)

            tk.Label(add_win, text="Command (for stdio):\nExecutable command", justify="left").grid(row=3, column=0, sticky="w", padx=15, pady=5)
            cmd_entry = ttk.Entry(add_win, width=40)
            cmd_entry.grid(row=3, column=1, padx=15, pady=5)

            def save_server():
                name = name_entry.get().strip()
                if not name:
                    messagebox.showerror("Error", "Server name is required")
                    return
                transport = transport_var.get()
                if transport == "http":
                    url = url_entry.get().strip()
                    if not url:
                        messagebox.showerror("Error", "URL is required for HTTP transport")
                        return
                    entry = {"name": name, "transport": "http", "url": url}
                else:
                    cmd = cmd_entry.get().strip()
                    if not cmd:
                        messagebox.showerror("Error", "Command is required for stdio transport")
                        return
                    entry = {"name": name, "transport": "stdio", "command": cmd, "args": []}
                
                self.config.setdefault("mcp_servers", []).append(entry)
                save_config(self.config, APP_DIR / "config.json")
                self.mcp_tree.insert("", "end", iid=name, values=(transport, entry.get("url", entry.get("command", ""))))
                add_win.destroy()

            ttk.Button(add_win, text="Save Server", command=save_server).grid(row=4, column=1, sticky="e", padx=15, pady=15)

        def discover_tools():
            selected = self.mcp_tree.selection()
            if not selected:
                messagebox.showinfo("MCP", "Select a server from the list first.")
                return
            name = selected[0]
            self.status.config(text="Discovering tools...")
            threading.Thread(target=lambda n=name: self._discover_worker(n), daemon=True).start()

        ttk.Button(controls, text="Add Server (Wizard)", command=add_server).pack(side="left")
        ttk.Button(controls, text="Discover Tools", command=discover_tools).pack(side="left", padx=8)

    def _on_mcp_select(self):
        selected = self.mcp_tree.selection()
        if selected:
            name = selected[0]
            for s in self.config.get("mcp_servers", []):
                if s["name"] == name:
                    info = f"Name: {s['name']}\nTransport: {s.get('transport', 'stdio')}\n"
                    if s.get("transport") == "http":
                        info += f"URL: {s.get('url', 'N/A')}"
                    else:
                        info += f"Command: {s.get('command', 'N/A')}\nArgs: {s.get('args', [])}"
                    self.server_detail.config(text=info)
                    break

    def _discover_worker(self, name):
        try:
            tools = self.mcp.list_tools(name)
            output = [f"Tools from {name} ({len(tools)} total):\n", "=" * 40 + "\n"]
            for t in tools:
                output.append(f"  {t['name']}\n")
                output.append(f"    Description: {t.get('description', 'N/A')}\n")
                schema = t.get('input_schema', {})
                if schema:
                    output.append(f"    Parameters: {json.dumps(schema, indent=6)}\n")
                output.append("\n")
            
            self.mcp_tools_text.config(state="normal")
            self.mcp_tools_text.delete("1.0", tk.END)
            self.mcp_tools_text.insert(tk.END, "".join(output))
            self.mcp_tools_text.config(state="disabled")
        except Exception as exc:
            self.mcp_tools_text.config(state="normal")
            self.mcp_tools_text.delete("1.0", tk.END)
            self.mcp_tools_text.insert(tk.END, f"Error discovering tools:\n{exc}")
            self.mcp_tools_text.config(state="disabled")
        finally:
            self.root.after(0, lambda: self.status.config(text="Ready"))

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
import sys
import os
from pathlib import Path

# Add the project directory to Python path
project_dir = Path(__file__).parent
sys.path.insert(0, str(project_dir))

# Run the app
if __name__ == "__main__":
    import tkinter as tk
    from app import App
    root = tk.Tk()
    App(root)
    root.mainloop()
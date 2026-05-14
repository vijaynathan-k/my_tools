import tkinter as tk
from tkinter import scrolledtext, messagebox, ttk
import subprocess
import threading
import queue
import datetime
import os
import time

HISTORY_FILE = "ssh_wrapper_history.txt"

class ToolTip:
    def __init__(self, widget):
        self.widget = widget
        self.tip_window = None

    def show_tip(self, text):
        if not text:
            self.hide_tip()
            return
        if self.tip_window:
            self.tip_window.destroy()

        self.tip_window = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        label = tk.Label(tw, text=text, justify=tk.LEFT,
                      background="#ffffe0", relief=tk.SOLID, borderwidth=1,
                      font=("Consolas", "10", "normal"), wraplength=500)
        label.pack(ipadx=5, ipady=2)
        tw.update_idletasks()
        
        x = self.widget.winfo_rootx()
        y = self.widget.winfo_rooty() - label.winfo_reqheight() - 5
        screen_width = self.widget.winfo_screenwidth()
        if (x + label.winfo_reqwidth()) > screen_width:
            x = screen_width - label.winfo_reqwidth() - 10
        if y < 0:
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 5
        tw.wm_geometry(f"+{int(x)}+{int(y)}")

    def hide_tip(self):
        if self.tip_window:
            self.tip_window.destroy()
            self.tip_window = None

class PuttyWrapper:
    def __init__(self, root):
        self.root = root
        self.root.title("Scalable SSH/Serial Wrapper")
        self.root.minsize(950, 550)

        self.command_history = self.load_history_from_file()
        self.is_manual_stop = False

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Paste & Send", command=self.paste_and_send)
        self.menu.add_command(label="Paste into Input", command=self.paste_to_entry)
        self.menu.add_separator()
        self.menu.add_command(label="Clear History", command=self.clear_history)

        # --- Top Control Panel (Grid Layout Fixed) ---
        top_frame = tk.LabelFrame(root, text=" Connection Settings ", padx=10, pady=10)
        top_frame.pack(fill="x", padx=10, pady=5)
        
        # Explicit column stretching weights (Fixed loop syntax)
        top_frame.columnconfigure(1, weight=2)
        top_frame.columnconfigure(3, weight=2)
        top_frame.columnconfigure(4, weight=1) # Give the Options frame room
        top_frame.columnconfigure(5, weight=0) # Static size button frame

        # Row 0
        tk.Label(top_frame, text="Host/COM:").grid(row=0, column=0, sticky="w")
        self.host_entry = tk.Entry(top_frame)
        self.host_entry.insert(0, "127.0.0.1")
        self.host_entry.grid(row=0, column=1, sticky="ew", padx=5, pady=2)

        tk.Label(top_frame, text="Port/Baud:").grid(row=0, column=2, sticky="w", padx=(10, 0))
        self.port_entry = tk.Entry(top_frame)
        self.port_entry.insert(0, "22")
        self.port_entry.grid(row=0, column=3, sticky="ew", padx=5, pady=2)

        # Row 1
        tk.Label(top_frame, text="Protocol:").grid(row=1, column=0, sticky="w")
        self.proto_var = tk.StringVar(value="ssh")
        self.proto_combo = ttk.Combobox(top_frame, textvariable=self.proto_var, state="readonly")
        self.proto_combo['values'] = ("ssh", "serial", "raw", "telnet", "rlogin")
        self.proto_combo.grid(row=1, column=1, sticky="ew", padx=5, pady=2)

        tk.Label(top_frame, text="Filters:").grid(row=1, column=2, sticky="w", padx=(10, 0))
        self.hide_entry = tk.Entry(top_frame)
        self.hide_entry.grid(row=1, column=3, sticky="ew", padx=5, pady=2)

        # Column 4: Options Framework (Ensures explicit visibility)
        opts_frame = tk.Frame(top_frame)
        opts_frame.grid(row=0, column=4, rowspan=2, padx=15, sticky="w")
        self.reconnect_var = tk.BooleanVar(value=False)
        self.chk_reconnect = tk.Checkbutton(opts_frame, text="Auto Reconnect", variable=self.reconnect_var)
        self.chk_reconnect.pack(anchor="w")

        # Action Buttons
        btn_frame = tk.Frame(top_frame)
        btn_frame.grid(row=0, column=5, rowspan=2, padx=(5, 0), sticky="e")
        self.btn_connect = tk.Button(btn_frame, text="CONNECT", bg="#28a745", fg="white", width=12, command=self.start_session)
        self.btn_connect.pack(fill="x", pady=2)
        self.btn_stop = tk.Button(btn_frame, text="STOP/RESET", bg="#dc3545", fg="white", width=12, command=self.stop_session, state="disabled")
        self.btn_stop.pack(fill="x", pady=2)

        # --- Terminal Section ---
        self.terminal = scrolledtext.ScrolledText(root, state='disabled', bg="#1e1e1e", fg="#d4d4d4", font=("Consolas", 11))
        self.terminal.pack(expand=True, fill="both", padx=10, pady=5)
        self.terminal.bind("<Button-3>", self.show_context_menu)

        # --- Bottom Command Bar ---
        cmd_frame = tk.Frame(root, padx=10, pady=10)
        cmd_frame.pack(fill="x")
        tk.Label(cmd_frame, text="Command:").pack(side="left")
        self.cmd_entry = ttk.Combobox(cmd_frame, font=("Consolas", 11), values=self.command_history)
        self.cmd_entry.pack(side="left", expand=True, fill="x", padx=10)
        
        self.tooltip = ToolTip(self.cmd_entry)
        self.cmd_entry.bind("<KeyRelease>", lambda e: self.tooltip.show_tip(self.cmd_entry.get()))
        self.cmd_entry.bind("<<ComboboxSelected>>", lambda e: self.tooltip.show_tip(self.cmd_entry.get()))
        self.cmd_entry.bind("<Enter>", lambda e: self.tooltip.show_tip(self.cmd_entry.get()))
        self.cmd_entry.bind("<Leave>", lambda e: self.tooltip.hide_tip())

        self.cmd_entry.bind("<Return>", lambda e: self.send_command())
        self.cmd_entry.bind("<Button-3>", self.show_context_menu)
        self.btn_send = tk.Button(cmd_frame, text="SEND DATA", command=self.send_command, state="disabled", width=12)
        self.btn_send.pack(side="right")

        self.process = None
        self.out_queue = queue.Queue()

    def load_history_from_file(self):
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    return [line.strip() for line in f.readlines() if line.strip()]
            except: return []
        return []

    def save_history_to_file(self):
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                for cmd in self.command_history: f.write(cmd + "\n")
        except: pass

    def clear_history(self):
        if messagebox.askyesno("Clear History", "Delete all saved commands?"):
            self.command_history = []
            self.cmd_entry['values'] = []
            if os.path.exists(HISTORY_FILE): os.remove(HISTORY_FILE)

    def show_context_menu(self, event):
        self.menu.tk_popup(event.x_root, event.y_root)

    def log_to_terminal(self, message, tag=None):
        self.terminal.config(state='normal')
        ts = datetime.datetime.now().strftime("[%H:%M:%S] ")
        self.terminal.insert(tk.END, ts + message + "\n", tag)
        self.terminal.see(tk.END)
        self.terminal.config(state='disabled')
        self.terminal.tag_config("sent", foreground="#569cd6")
        self.terminal.tag_config("warn", foreground="#e2c08d")

    def start_session(self, is_auto=False):
        if not is_auto: self.is_manual_stop = False
        host, port, proto = self.host_entry.get().strip(), self.port_entry.get().strip(), self.proto_var.get()
        cmd = ["plink.exe", f"-{proto}"]
        if proto == "serial":
            cmd.append(host)
            if port: cmd.extend(["-sercfg", f"{port},8,n,1,n"])
        else: cmd.extend(["-P", port, host])

        try:
            self.process = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, 
                                          stderr=subprocess.STDOUT, text=True, bufsize=1, shell=False)
            self.btn_connect.config(state="disabled", bg="#6c757d")
            self.btn_stop.config(state="normal")
            self.btn_send.config(state="normal")
            self.log_to_terminal(f"--- {'AUTO-RECONNECTING' if is_auto else 'OPENING'} {proto.upper()} TO {host} ---")
            threading.Thread(target=self.read_output, daemon=True).start()
            self.root.after(100, self.update_terminal)
        except Exception as e:
            self.log_to_terminal(f"Error: {e}", tag="warn")
            self.reset_ui_buttons()

    def stop_session(self):
        self.is_manual_stop = True
        if self.process: self.process.terminate()
        self.log_to_terminal("--- SESSION CLOSED MANUALLY ---")
        self.reset_ui_buttons()

    def reset_ui_buttons(self):
        self.btn_connect.config(state="normal", bg="#28a745")
        self.btn_stop.config(state="disabled")
        self.btn_send.config(state="disabled")

    def read_output(self):
        try:
            while self.process and self.process.poll() is None:
                line = self.process.stdout.readline()
                if line: self.out_queue.put(line.strip())
                else: break
        except: pass
        finally:
            if self.reconnect_var.get() and not self.is_manual_stop:
                self.log_to_terminal("Connection lost. Retrying in 3 seconds...", tag="warn")
                time.sleep(3)
                self.root.after(0, lambda: self.start_session(is_auto=True))
            else: self.root.after(0, self.reset_ui_buttons)

    def update_terminal(self):
        filters = [f.strip() for f in self.hide_entry.get().split(",") if f.strip()]
        while not self.out_queue.empty():
            line = self.out_queue.get()
            if not any(f.lower() in line.lower() for f in filters): self.log_to_terminal(line)
        if self.process and self.process.poll() is None: self.root.after(100, self.update_terminal)

    def send_command(self):
        cmd = self.cmd_entry.get().strip()
        if not cmd: return
        if self.process and self.process.poll() is None:
            try:
                if cmd in self.command_history: self.command_history.remove(cmd)
                self.command_history.insert(0, cmd)
                self.cmd_entry['values'] = self.command_history[:50]
                self.save_history_to_file()
                self.log_to_terminal(f"SEND > {cmd}", tag="sent")
                self.process.stdin.write(cmd + "\n"); self.process.stdin.flush()
                self.cmd_entry.set(''); self.tooltip.hide_tip()
            except Exception as e: self.log_to_terminal(f"Error: {e}")

    def paste_to_entry(self):
        try: 
            self.cmd_entry.insert(tk.INSERT, self.root.clipboard_get())
            self.tooltip.show_tip(self.cmd_entry.get())
        except: pass

    def paste_and_send(self):
        try: self.cmd_entry.set(self.root.clipboard_get()); self.send_command()
        except: pass

if __name__ == "__main__":
    root = tk.Tk()
    app = PuttyWrapper(root)
    root.mainloop()

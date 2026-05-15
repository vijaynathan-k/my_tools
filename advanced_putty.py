import tkinter as tk
from tkinter import scrolledtext, messagebox, ttk
import subprocess
import threading
import queue
import datetime
import os
import time
import json

HISTORY_FILE = "ssh_wrapper_history.json"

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

        display_text = text
        try:
            # Validate and pretty-print standard top-level JSON command payloads
            parsed_json = json.loads(text)
            display_text = json.dumps(parsed_json, indent=4)
        except (json.JSONDecodeError, TypeError):
            # Fallback to displaying raw string content if it isn't JSON data
            pass

        self.tip_window = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        label = tk.Label(tw, text=display_text, justify=tk.LEFT,
                      background="#ffffe0", relief=tk.SOLID, borderwidth=1,
                      font=("Consolas", "10", "normal"), wraplength=700)
        label.pack(ipadx=8, ipady=4)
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
        self.process = None
        self.out_queue = queue.Queue()

        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Paste & Send", command=self.paste_and_send)
        self.menu.add_command(label="Paste into Input", command=self.paste_to_entry)
        self.menu.add_separator()
        self.menu.add_command(label="Clear History", command=self.clear_history)

        # --- Top Control Panel ---
        top_frame = tk.LabelFrame(root, text=" Connection Settings ", padx=10, pady=10)
        top_frame.pack(fill="x", padx=10, pady=5)
        
        top_frame.columnconfigure(1, weight=2)
        top_frame.columnconfigure(3, weight=2)
        top_frame.columnconfigure(4, weight=1) 
        top_frame.columnconfigure(5, weight=0) 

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

        # Options Frame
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
        
        # Operational Input Triggers
        self.cmd_entry.bind("<KeyRelease>", lambda e: self.tooltip.show_tip(self.cmd_entry.get()))
        self.cmd_entry.bind("<<ComboboxSelected>>", lambda e: self.on_combobox_select())
        self.cmd_entry.bind("<Enter>", lambda e: self.tooltip.show_tip(self.cmd_entry.get()))
        self.cmd_entry.bind("<Leave>", lambda e: self.tooltip.hide_tip())
        self.cmd_entry.bind("<Return>", lambda e: self.send_command())
        self.cmd_entry.bind("<Button-3>", self.show_context_menu)

        self.btn_send = tk.Button(cmd_frame, text="SEND DATA", command=self.send_command, state="disabled", width=12)
        self.btn_send.pack(side="right")
        
        self.root.after(100, self.process_queue)

    def on_combobox_select(self):
        self.tooltip.hide_tip()
        # Enforce microtask delay so widget string synchronization updates cleanly
        self.root.after(50, lambda: self.tooltip.show_tip(self.cmd_entry.get()))

    def load_history_from_file(self):
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        # Strip extraneous return formatting values
                        return [str(cmd).replace("\r", "").replace("\n", "") for cmd in data if str(cmd).strip()]
            except: 
                return []
        return []

    def save_history_to_file(self):
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(self.command_history, f, ensure_ascii=False, indent=4)
        except: 
            pass

    def clear_history(self):
        if messagebox.askyesno("Clear History", "Delete all saved commands?"):
            self.command_history = []
            self.cmd_entry['values'] = []
            if os.path.exists(HISTORY_FILE): 
                os.remove(HISTORY_FILE)

    def show_context_menu(self, event):
        self.menu.tk_popup(event.x_root, event.y_root)

    def paste_to_entry(self):
        try:
            clipboard = self.root.clipboard_get()
            self.cmd_entry.set(clipboard)
        except tk.TclError:
            pass

    def paste_and_send(self):
        try:
            clipboard = self.root.clipboard_get()
            self.cmd_entry.set(clipboard)
            self.send_command()
        except tk.TclError:
            pass

    def log_to_terminal(self, message, tag=None):
        self.terminal.config(state='normal')
        ts = datetime.datetime.now().strftime("[%H:%M:%S] ")
        self.terminal.insert(tk.END, ts + message + "\n", tag)
        self.terminal.see(tk.END)
        self.terminal.config(state='disabled')
        self.terminal.tag_config("sent", foreground="#569cd6")
        self.terminal.tag_config("warn", foreground="#e2c08d")

    def start_session(self, is_auto=False):
        if not is_auto: 
            self.is_manual_stop = False
        host, port, proto = self.host_entry.get().strip(), self.port_entry.get().strip(), self.proto_var.get()
        cmd = ["plink.exe", f"-{proto}"]
        if proto == "serial":
            cmd.append(host)
            if port: 
                cmd.extend(["-sercfg", f"{port},8,n,1,n"])
        else: 
            cmd.extend(["-P", port, host])

        try:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            
            self.process = subprocess.Popen(
                cmd, 
                stdin=subprocess.PIPE, 
                stdout=subprocess.PIPE, 
                stderr=subprocess.STDOUT, 
                text=False, 
                startupinfo=startupinfo,
                shell=False
            )
            
            self.btn_connect.config(state="disabled", bg="#6c757d")
            self.btn_stop.config(state="normal")
            self.btn_send.config(state="normal")
            self.log_to_terminal(f"--- {'AUTO-RECONNECTING' if is_auto else 'OPENING'} {proto.upper()} TO {host} ---")
            
            threading.Thread(target=self.read_stream, daemon=True).start()
            threading.Thread(target=self.monitor_lifecycle, daemon=True).start()
            
        except Exception as e:
            self.log_to_terminal(f"Connection Failed: {str(e)}", "warn")
            self.stop_session()

    def read_stream(self):
        buffer = bytearray()
        while self.process and self.process.poll() is None:
            try:
                char = self.process.stdout.read(1)
                if not char:
                    break
                if char == b'\n':
                    line = buffer.decode('utf-8', errors='replace').rstrip('\r')
                    self.out_queue.put(line)
                    buffer.clear()
                else:
                    buffer.extend(char)
            except Exception:
                break

    def monitor_lifecycle(self):
        if self.process:
            self.process.wait()
        self.out_queue.put("PROCESS_EXIT_SIGNAL")

    def process_queue(self):
        try:
            while True:
                msg = self.out_queue.get_nowait()
                if msg == "PROCESS_EXIT_SIGNAL":
                    self.handle_disconnect_cleanup()
                else:
                    filter_text = self.hide_entry.get().strip()
                    if filter_text and filter_text in msg:
                        continue
                    self.log_to_terminal(msg)
        except queue.Empty:
            pass
        self.root.after(100, self.process_queue)

    def handle_disconnect_cleanup(self):
        self.log_to_terminal("Session disconnected.", "warn")
        self.btn_connect.config(state="normal", bg="#28a745")
        self.btn_stop.config(state="disabled")
        self.btn_send.config(state="disabled")
        self.process = None

        if self.reconnect_var.get() and not self.is_manual_stop:
            self.log_to_terminal("Reconnecting context in 3 seconds...", "warn")
            self.root.after(3000, lambda: self.start_session(is_auto=True))

    def send_command(self):
        cmd_text = self.cmd_entry.get().strip()
        if not cmd_text or not self.process:
            return

        try:
            # Transmit unmodified raw payload data string
            self.process.stdin.write((cmd_text + "\n").encode('utf-8'))
            self.process.stdin.flush()
            self.log_to_terminal(f"-> {cmd_text}", "sent")

            if cmd_text in self.command_history:
                self.command_history.remove(cmd_text)
            self.command_history.insert(0, cmd_text)
            self.command_history = self.command_history[:50]
            
            self.cmd_entry['values'] = self.command_history
            self.save_history_to_file()
            self.cmd_entry.set("")
            self.tooltip.hide_tip()
        except Exception as e:
            self.log_to_terminal(f"Transmission error: {str(e)}", "warn")

    def stop_session(self):
        self.is_manual_stop = True
        if self.process:
            try:
                self.process.terminate()
            except:
                pass
        self.handle_disconnect_cleanup()

if __name__ == "__main__":
    root = tk.Tk()
    app = PuttyWrapper(root)
    root.mainloop()

import os
import threading
import re
import queue
import tkinter as tk
from tkinter import filedialog, messagebox
from tkinter.ttk import Progressbar
import customtkinter as ctk
import yt_dlp
import subprocess

# ----------------------------
# Configuration / Globals
# ----------------------------
ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")

ydl_instance = None
download_thread = None
stop_requested = False
progress_queue = queue.Queue()

# ----------------------------
# Douyin helpers
# ----------------------------
def extract_douyin_video_id(url: str):
    if not url:
        return None
    m = re.search(r"/video/(\d+)", url)
    if m: return m.group(1)
    m = re.search(r"[?&]vid=(\d+)", url)
    if m: return m.group(1)
    m = re.search(r"(\d{8,})", url)
    if m: return m.group(1)
    return None

def fix_douyin_video_url(url: str):
    vid = extract_douyin_video_id(url)
    if vid: return f"https://www.douyin.com/video/{vid}"
    return None

def is_douyin_profile_url(url: str):
    if not url: return False
    return bool(re.search(r"douyin\.com/(user|c|/u)/", url))

# ----------------------------
# Platform detection
# ----------------------------
def normalize_input(text):
    if not text: return None
    s = text.strip()
    if re.match(r'^https?://', s):
        if "youtube.com" in s or "youtu.be" in s: return {"platform": "youtube", "url": s}
        if "tiktok.com" in s: return {"platform": "tiktok", "url": s}
        if "douyin.com" in s: return {"platform": "douyin", "url": s}
        if "instagram.com" in s: return {"platform": "instagram", "url": s}
        if "facebook.com" in s or "fb.watch" in s: return {"platform": "facebook", "url": s}
        return {"platform": "unknown", "url": s}
    uname = s[1:] if s.startswith("@") else s
    return {
        "platform": "username",
        "username": uname,
        "candidates": {
            "tiktok": f"https://www.tiktok.com/@{uname}",
            "douyin": f"https://www.douyin.com/user/{uname}",
            "instagram": f"https://www.instagram.com/{uname}/",
            "facebook": f"https://www.facebook.com/{uname}/",
            "youtube_channel_guess": f"https://www.youtube.com/@{uname}"
        }
    }

# ----------------------------
# yt-dlp progress hook
# ----------------------------
def progress_hook(d):
    global stop_requested
    try:
        if stop_requested:
            raise yt_dlp.utils.DownloadError("Download stopped by user")
        progress_queue.put(d)
    except Exception as e:
        progress_queue.put({"status": "error", "error": str(e)})
        raise

# ----------------------------
# Download runner
# ----------------------------
def build_outtmpl(destination: str, naming_choice: str):
    if naming_choice == "C":
        return os.path.join(destination, "%(extractor)s", "%(uploader)s", "%(title)s.%(ext)s")
    if naming_choice == "A":
        return os.path.join(destination, "douyin", "%(uploader)s", "%(title)s.%(ext)s")
    if naming_choice == "B":
        return os.path.join(destination, "douyin", "%(id)s.%(ext)s")
    return os.path.join(destination, "%(extractor)s", "%(uploader)s", "%(title)s.%(ext)s")

def run_download(target_url, destination, naming_choice="C", extra_opts=None, download_type="default"):
    global ydl_instance, stop_requested
    stop_requested = False

    outtmpl = build_outtmpl(destination, naming_choice)

    # Set format based on download_type
    if download_type == "default":
        fmt = "bestvideo+bestaudio/best"
    elif download_type == "video":
        # Force video+audio in one MP4
        fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]"
    elif download_type == "audio":
        fmt = "bestaudio/best"

    ydl_opts = {
        "outtmpl": outtmpl,
        "progress_hooks": [progress_hook],
        "noplaylist": False,
        "format": fmt,
        "merge_output_format": "mp4",
        "ignoreerrors": True,
        "no_color": True,
        "quiet": False,
        "verbose": False,
        "ffmpeg_location": "ffmpeg",
        "geo_bypass": True,
    }

    if extra_opts: ydl_opts.update(extra_opts)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl_instance = ydl
            ydl.download([target_url])

        # Audio-only extraction for Option 3
        if download_type == "audio":
            for root_dir, _, files in os.walk(destination):
                for f in files:
                    if f.endswith(".mp4"):
                        full_path = os.path.join(root_dir, f)
                        audio_path = os.path.splitext(full_path)[0] + ".mp3"
                        cmd = ["ffmpeg", "-y", "-i", full_path, "-vn", "-acodec", "mp3", audio_path]
                        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        os.remove(full_path)

        progress_queue.put({"status": "finished", "message": "All downloads complete."})
    except Exception as e:
        progress_queue.put({"status": "error", "error": str(e)})
    finally:
        ydl_instance = None

# ----------------------------
# Progress polling
# ----------------------------
def poll_progress():
    try:
        while not progress_queue.empty():
            d = progress_queue.get_nowait()
            status = d.get("status")
            if status == "downloading":
                percent_str = d.get("_percent_str", "0.0%").strip()
                try: percent = float(percent_str.replace('%', '').strip())
                except: percent = 0.0
                progress_var.set(min(max(percent, 0), 100))
                filename = d.get("filename") or d.get("info_dict", {}).get("title", "Downloading")
                status_text.set(f"Downloading: {os.path.basename(filename)} ({percent_str})")
            elif status == "finished":
                status_text.set("File finished: " + os.path.basename(d.get("filename", "Unknown")))
                progress_var.set(100)
            elif status == "error":
                status_text.set("Error: " + d.get("error", "Unknown"))
                progress_var.set(0)
                download_btn.configure(state="normal")
                stop_btn.configure(state="disabled")
            elif d.get("status") is None and d.get("message"):
                status_text.set(d.get("message"))
                progress_var.set(0)
            elif d.get("status") == "finished_all" or d.get("message") == "All downloads complete.":
                status_text.set("Download complete!")
                progress_var.set(100)
                download_btn.configure(state="normal")
                stop_btn.configure(state="disabled")
            else:
                msg = d.get("message") or str(d)
                status_text.set(msg)
    except Exception as e:
        status_text.set("Poll error: " + str(e))
    finally:
        root.after(300, poll_progress)

# ----------------------------
# UI actions
# ----------------------------
def choose_directory():
    folder = filedialog.askdirectory()
    if folder: dest_var.set(folder)

def start_download():
    global download_thread, stop_requested
    user_input = url_entry.get().strip()
    destination = dest_var.get().strip()
    naming_choice = naming_var.get()
    download_type = download_type_var.get()

    if not user_input or not destination:
        messagebox.showerror("Error", "Enter URL/username and destination folder.")
        return

    parsed = normalize_input(user_input)
    if parsed is None: messagebox.showerror("Error", "Input not recognized."); return

    target_platform, target_url, extra_opts = None, None, {}
    if parsed.get("platform") == "username":
        def on_pick(p):
            nonlocal target_platform, target_url, pick_win
            target_platform = p
            target_url = parsed["candidates"].get(p)
            pick_win.destroy()
        pick_win = ctk.CTkToplevel(root)
        pick_win.title("Pick Platform")
        pick_win.geometry("360x260")
        pick_win.grab_set()
        ctk.CTkLabel(pick_win, text=f"Username detected: @{parsed['username']}\nChoose platform:", wraplength=340).pack(pady=12)
        btn_frame = ctk.CTkFrame(pick_win)
        btn_frame.pack(pady=8, padx=6, fill="x")
        platforms = ["tiktok", "douyin", "instagram", "facebook", "youtube_channel_guess"]
        for p in platforms:
            display = p.replace("_", " ").title()
            ctk.CTkButton(btn_frame, text=display, width=140, height=36, command=lambda p=p: on_pick(p)).pack(pady=6, padx=6)
        root.wait_window(pick_win)
        if not target_url: status_text.set("Download cancelled."); return
        if target_platform == "youtube_channel_guess": target_platform = "youtube"
    else:
        target_platform = parsed.get("platform")
        target_url = parsed.get("url")

    if target_platform == "douyin":
        cookies_path = os.path.join(os.getcwd(), "cookies.txt")
        if os.path.exists(cookies_path): extra_opts['cookiefile'] = cookies_path
        vid = extract_douyin_video_id(target_url)
        if vid: target_url = f"https://www.douyin.com/video/{vid}"

    download_btn.configure(state="disabled")
    stop_btn.configure(state="normal")
    status_text.set(f"Starting download from {target_platform} ...")
    progress_var.set(0)

    download_thread = threading.Thread(target=run_download, args=(target_url, destination, naming_choice, extra_opts, download_type), daemon=True)
    download_thread.start()

def stop_download():
    global stop_requested
    if messagebox.askyesno("Stop download", "Are you sure you want to stop the download?"):
        stop_requested = True
        status_text.set("Stopping download...")

# ----------------------------
# Video Editor Module
# ----------------------------
class VideoEditor(ctk.CTkToplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("Video Editor - Batch Processing")
        self.geometry("600x500")
        self.resizable(True, True)
        
        self.input_path = tk.StringVar()
        self.is_processing = False
        self.stop_processing = False

        # UI Layout
        self.create_widgets()

    def create_widgets(self):
        # Input Selection
        input_frame = ctk.CTkFrame(self)
        input_frame.pack(fill="x", padx=10, pady=10)
        
        ctk.CTkLabel(input_frame, text="Select Video File or Folder:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=5, pady=5)
        
        entry_row = ctk.CTkFrame(input_frame, fg_color="transparent")
        entry_row.pack(fill="x", padx=5, pady=5)
        
        ctk.CTkEntry(entry_row, textvariable=self.input_path).pack(side="left", fill="x", expand=True, padx=(0, 5))
        ctk.CTkButton(entry_row, text="File", width=60, command=self.browse_file).pack(side="left", padx=2)
        ctk.CTkButton(entry_row, text="Folder", width=60, command=self.browse_folder).pack(side="left", padx=2)

        # Options
        opts_frame = ctk.CTkFrame(self)
        opts_frame.pack(fill="x", padx=10, pady=10)
        ctk.CTkLabel(opts_frame, text="Processing Options:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=5, pady=5)

        self.flip_var = tk.BooleanVar()
        self.speed_var = tk.BooleanVar()
        self.meta_var = tk.BooleanVar()

        ctk.CTkCheckBox(opts_frame, text="Mirror / Flip Video (Horizontal)", variable=self.flip_var).pack(anchor="w", padx=10, pady=2)
        ctk.CTkCheckBox(opts_frame, text="Speed Up (1.1x)", variable=self.speed_var).pack(anchor="w", padx=10, pady=2)
        ctk.CTkCheckBox(opts_frame, text="Remove Metadata", variable=self.meta_var).pack(anchor="w", padx=10, pady=2)

        # Progress & Actions
        action_frame = ctk.CTkFrame(self)
        action_frame.pack(fill="both", expand=True, padx=10, pady=10)

        self.progress_bar = Progressbar(action_frame, orient="horizontal", mode="determinate")
        self.progress_bar.pack(fill="x", padx=10, pady=10)
        
        self.status_lbl = ctk.CTkLabel(action_frame, text="Ready", wraplength=560)
        self.status_lbl.pack(fill="x", padx=10, pady=5)

        btn_row = ctk.CTkFrame(action_frame, fg_color="transparent")
        btn_row.pack(pady=10)
        
        self.start_btn = ctk.CTkButton(btn_row, text="Start Processing", command=self.start_processing, width=150, height=40)
        self.start_btn.pack(side="left", padx=10)
        
        self.stop_btn = ctk.CTkButton(btn_row, text="Stop", command=self.stop_action, width=100, height=40, state="disabled", fg_color="darkred")
        self.stop_btn.pack(side="left", padx=10)

    def browse_file(self):
        f = filedialog.askopenfilename(filetypes=[("Video files", "*.mp4 *.mov *.avi *.mkv")])
        if f: self.input_path.set(f)

    def browse_folder(self):
        d = filedialog.askdirectory()
        if d: self.input_path.set(d)

    def stop_action(self):
        if self.is_processing:
            if messagebox.askyesno("Stop", "Stop processing?"):
                self.stop_processing = True
                self.status_lbl.configure(text="Stopping...")

    def start_processing(self):
        path = self.input_path.get().strip()
        if not path or not os.path.exists(path):
            messagebox.showerror("Error", "Invalid path selected.")
            return
        
        if not (self.flip_var.get() or self.speed_var.get() or self.meta_var.get()):
            messagebox.showwarning("Warning", "No processing options selected.")
            return

        self.is_processing = True
        self.stop_processing = False
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        
        threading.Thread(target=self.run_batch, args=(path,), daemon=True).start()

    def run_batch(self, path):
        files_to_process = []
        if os.path.isfile(path):
            files_to_process = [path]
            output_dir = os.path.dirname(path)
        else:
            output_dir = os.path.join(path, "edited")
            if not os.path.exists(output_dir):
                os.makedirs(output_dir, exist_ok=True)
            for f in os.listdir(path):
                if f.lower().endswith(('.mp4', '.mov', '.avi', '.mkv')):
                    files_to_process.append(os.path.join(path, f))

        total = len(files_to_process)
        if total == 0:
            self.finish_processing("No video files found.")
            return

        self.status_lbl.configure(text=f"Found {total} files. Starting...")
        
        for i, input_file in enumerate(files_to_process):
            if self.stop_processing:
                break
            
            filename = os.path.basename(input_file)
            self.status_lbl.configure(text=f"Processing ({i+1}/{total}): {filename}")
            self.progress_bar['value'] = (i / total) * 100
            
            # Determine output path
            if os.path.isfile(path):
                name, ext = os.path.splitext(input_file)
                output_file = f"{name}_edited{ext}"
            else:
                output_file = os.path.join(output_dir, filename)

            try:
                self.process_video_file(input_file, output_file)
            except Exception as e:
                print(f"Error processing {filename}: {e}")
        
        self.finish_processing("Processing complete!" if not self.stop_processing else "Stopped by user.")

    def process_video_file(self, input_path, output_path):
        # Build ffmpeg command
        cmd = ["ffmpeg", "-y", "-i", input_path]
        
        filters = []
        if self.flip_var.get():
            filters.append("hflip")
        
        if self.speed_var.get():
            filters.append("setpts=PTS/1.1")
            
        # Constructing filter args
        vf_chain = ",".join(filters)
        
        if vf_chain:
            cmd.extend(["-vf", vf_chain])
            
        if self.speed_var.get():
             cmd.extend(["-af", "atempo=1.1"])

        if self.meta_var.get():
            cmd.extend(["-map_metadata", "-1"])

        cmd.append(output_path)
        
        # Run ffmpeg
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def finish_processing(self, msg):
        self.is_processing = False
        self.status_lbl.configure(text=msg)
        self.progress_bar['value'] = 100
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")

def open_video_editor():
    VideoEditor(root)

# ----------------------------
# Build GUI
# ----------------------------
root = ctk.CTk()
root.title("SVB Tool — Multi-platform Downloader")
root.geometry("960x580")
root.resizable(True, True)

top_frame = ctk.CTkFrame(root); top_frame.pack(fill="x", padx=12, pady=12)
ctk.CTkLabel(top_frame, text="SVB Tool — Multi-platform Downloader", font=ctk.CTkFont(size=20, weight="bold")).pack(side="left", padx=6)
ctk.CTkButton(top_frame, text="Video Editor", command=open_video_editor, width=120, fg_color="#2B2B2B", border_width=1, border_color="gray").pack(side="right", padx=6)

center = ctk.CTkFrame(root); center.pack(expand=True, fill="both", padx=12, pady=(0,12))
left_col = ctk.CTkFrame(center); left_col.grid(row=0, column=0, sticky="nsew", padx=(12,6), pady=12)
center.grid_columnconfigure(0, weight=1); center.grid_columnconfigure(1, weight=1)

# URL & destination
ctk.CTkLabel(left_col, text="Enter profile URL or @username:", anchor="w").pack(padx=10, pady=(10,4), fill="x")
url_entry = ctk.CTkEntry(left_col, width=520); url_entry.pack(padx=10, pady=(0,8), fill="x")
ctk.CTkLabel(left_col, text="Destination folder:", anchor="w").pack(padx=10, pady=(8,4), fill="x")
dest_var = tk.StringVar(value=os.path.expanduser("~/Downloads"))
ctk.CTkEntry(left_col, textvariable=dest_var, width=420, state="normal").pack(padx=10, pady=(0,6), fill="x")
ctk.CTkButton(left_col, text="Browse", command=choose_directory, width=120).pack(padx=10, pady=(0,12), anchor="w")

# Naming
ctk.CTkLabel(left_col, text="Filename / folder naming (choose A/B/C):", anchor="w").pack(padx=10, pady=(6,4), fill="x")
naming_var = tk.StringVar(value="C")
naming_frame = ctk.CTkFrame(left_col); naming_frame.pack(padx=10, pady=(0,8), fill="x")
ctk.CTkRadioButton(naming_frame, text="A: /douyin/<username>/<title>", variable=naming_var, value="A").pack(anchor="w", padx=6, pady=4)
ctk.CTkRadioButton(naming_frame, text="B: /douyin/<video_id>.ext", variable=naming_var, value="B").pack(anchor="w", padx=6, pady=4)
ctk.CTkRadioButton(naming_frame, text="C: default extractor/uploader/title", variable=naming_var, value="C").pack(anchor="w", padx=6, pady=4)

# Download type
ctk.CTkLabel(left_col, text="Download type:", anchor="w").pack(padx=10, pady=(6,4), fill="x")
download_type_var = tk.StringVar(value="default")
type_frame = ctk.CTkFrame(left_col); type_frame.pack(padx=10, pady=(0,8), fill="x")
ctk.CTkRadioButton(type_frame, text="Default (video + audio)", variable=download_type_var, value="default").pack(anchor="w", padx=6, pady=4)
ctk.CTkRadioButton(type_frame, text="Video with sound (single MP4)", variable=download_type_var, value="video").pack(anchor="w", padx=6, pady=4)
ctk.CTkRadioButton(type_frame, text="Audio only (MP3)", variable=download_type_var, value="audio").pack(anchor="w", padx=6, pady=4)

download_btn = ctk.CTkButton(left_col, text="Download", command=start_download, width=160, height=44); download_btn.pack(padx=10, pady=(6,8), anchor="w")
stop_btn = ctk.CTkButton(left_col, text="Stop", command=stop_download, width=120, height=40, state="disabled"); stop_btn.pack(padx=10, pady=(0,6), anchor="w")

# Right column
right_col = ctk.CTkFrame(center); right_col.grid(row=0, column=1, sticky="nsew", padx=(6,12), pady=12)
ctk.CTkLabel(right_col, text="Progress", anchor="w").pack(padx=12, pady=(8,6), fill="x")
progress_var = tk.DoubleVar(value=0.0)
Progressbar(right_col, orient="horizontal", length=420, mode="determinate", variable=progress_var, maximum=100).pack(padx=12, pady=(4,12))
status_text = tk.StringVar(value="Idle")
ctk.CTkLabel(right_col, textvariable=status_text, anchor="w", wraplength=420).pack(padx=12, pady=(6,12), fill="x")
help_text = ("Supported: YouTube, TikTok, Douyin, Instagram, Facebook.\n"
             "Option 2 downloads a single MP4 video with sound visible.\n"
             "Audio only extracts MP3.")
ctk.CTkLabel(right_col, text=help_text, anchor="w", wraplength=420, fg_color="transparent").pack(padx=12, pady=(6,12))

footer = ctk.CTkFrame(root); footer.pack(fill="x", padx=12, pady=(0,12))
ctk.CTkLabel(footer, text="Make sure yt-dlp and ffmpeg are installed.", anchor="w").pack(padx=8, pady=6, side="left")

root.after(300, poll_progress)
root.mainloop()

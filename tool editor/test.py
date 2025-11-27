import os
import threading
import re
import queue
import tkinter as tk
from tkinter import filedialog, messagebox
from PIL import Image, ImageTk
import yt_dlp
import customtkinter as ctk
from tkinter.ttk import Progressbar

# ----------------------------
# Configuration / Globals
# ----------------------------
ctk.set_appearance_mode("System")   # "Dark" or "Light" or "System"
ctk.set_default_color_theme("blue")

ydl_instance = None          # active yt-dlp YoutubeDL instance
download_thread = None
stop_requested = False       # flag set when user clicks Stop
progress_queue = queue.Queue()  # queue to send progress updates from hook -> UI

# ----------------------------
# Douyin helpers
# ----------------------------
def extract_douyin_video_id(url: str):
    """
    Extract a Douyin video ID from a variety of URL forms:
      - https://www.douyin.com/video/1234567890
      - ...?vid=1234567890
      - messy user page with vid param
    Returns the ID as string or None.
    """
    if not url:
        return None
    # direct /video/<id>
    m = re.search(r"/video/(\d+)", url)
    if m:
        return m.group(1)
    # vid= parameter
    m = re.search(r"[?&]vid=(\d+)", url)
    if m:
        return m.group(1)
    # share short links sometimes:
    m = re.search(r"(\d{8,})", url)
    if m:
        # cautious: fallback — returns the first long number if it looks like a video id
        return m.group(1)
    return None

def fix_douyin_video_url(url: str):
    """Turn any Douyin-related URL into a clean /video/<id> URL if possible."""
    vid = extract_douyin_video_id(url)
    if vid:
        return f"https://www.douyin.com/video/{vid}"
    return None

def is_douyin_profile_url(url: str):
    """
    Return True if URL looks like a Douyin user/profile link (not a direct video).
    e.g. https://www.douyin.com/user/MS4wLjABAAAA...
    """
    if not url:
        return False
    return bool(re.search(r"douyin\.com/(user|c|/u)/", url))

# ----------------------------
# Helpers: platform detection
# ----------------------------
def normalize_input(text):
    """
    Accepts either:
      - full profile URL (youtube, tiktok, douyin, instagram, facebook)
      - username with or without @ (e.g. @user or user)
    Returns a dict with platform and url/username/candidates.
    """
    if not text:
        return None

    s = text.strip()

    # If looks like a URL, try to detect platform
    if re.match(r'^https?://', s):
        if "youtube.com" in s or "youtu.be" in s:
            return {"platform": "youtube", "url": s}
        if "tiktok.com" in s:
            return {"platform": "tiktok", "url": s}
        if "douyin.com" in s:
            return {"platform": "douyin", "url": s}
        if "instagram.com" in s:
            return {"platform": "instagram", "url": s}
        if "facebook.com" in s or "fb.watch" in s:
            return {"platform": "facebook", "url": s}
        # Unknown full URL
        return {"platform": "unknown", "url": s}

    # If looks like username (with @ or not), map to multiple profiles:
    uname = s[1:] if s.startswith("@") else s
    return {
        "platform": "username",
        "username": uname,
        "candidates": {
            "tiktok": f"https://www.tiktok.com/@{uname}",
            "douyin": f"https://www.douyin.com/user/{uname}",
            "instagram": f"https://www.instagram.com/{uname}/",
            "facebook": f"https://www.facebook.com/{uname}",
            "youtube_channel_guess": f"https://www.youtube.com/@{uname}"
        }
    }

# ----------------------------
# yt-dlp progress hook & stop logic
# ----------------------------
def progress_hook(d):
    """
    yt-dlp progress hook called frequently. We put info into a queue
    and raise an exception if stop_requested is True to cancel the download.
    """
    global stop_requested
    try:
        if stop_requested:
            # raise an exception recognized by yt-dlp to stop
            raise yt_dlp.utils.DownloadError("Download stopped by user")

        # Put statuses into the queue for UI consumption
        progress_queue.put(d)
    except Exception as e:
        # Ensure exceptions are bubbled correctly
        progress_queue.put({"status": "error", "error": str(e)})
        raise

# ----------------------------
# Download runner
# ----------------------------
def build_outtmpl(destination: str, naming_choice: str):
    """
    naming_choice: "A", "B", or "C"
      A -> /douyin/<username>/<title>.ext
      B -> /douyin/<video_id>.ext
      C -> default %(extractor)s/%(uploader)s/%(title)s.%(ext)s
    Note: This function returns a pattern that yt-dlp will expand.
    We'll use platform-specific extractors where possible.
    """
    # Use extractor/uploader/title for C (same as previous behavior)
    if naming_choice == "C":
        return os.path.join(destination, "%(extractor)s", "%(uploader)s", "%(title)s.%(ext)s")
    # For A and B we provide templates that include "douyin" folder
    if naming_choice == "A":
        # We use uploader if available; otherwise fallback to uploader id.
        return os.path.join(destination, "douyin", "%(uploader)s", "%(title)s.%(ext)s")
    if naming_choice == "B":
        # Video-ID-based: use id in filename
        # Some extractors expose "id" or "id" inside info dict; use %(id)s
        return os.path.join(destination, "douyin", "%(id)s.%(ext)s")
    # fallback
    return os.path.join(destination, "%(extractor)s", "%(uploader)s", "%(title)s.%(ext)s")

def run_download(target_url, destination, naming_choice="C", extra_opts=None):
    """
    Runs yt-dlp with options. This runs in a background thread.
    """
    global ydl_instance, stop_requested
    stop_requested = False

    outtmpl = build_outtmpl(destination, naming_choice)

    ydl_opts = {
        "outtmpl": outtmpl,
        "progress_hooks": [progress_hook],
        "noplaylist": False,               # allow playlist/profile downloads
        "merge_output_format": "mp4",
        "no_color": True,
        "ignoreerrors": True,              # continue on non-fatal errors
        "quiet": False,
        "verbose": False,
    }

    # Merge extra options if provided
    if extra_opts:
        ydl_opts.update(extra_opts)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl_instance = ydl
            # start download (single URL or profile URL)
            ydl.download([target_url])

        progress_queue.put({"status": "finished", "message": "All downloads complete."})
    except Exception as e:
        # pass error to UI via queue
        progress_queue.put({"status": "error", "error": str(e)})
    finally:
        ydl_instance = None

# ----------------------------
# UI Update worker for progress queue
# ----------------------------
def poll_progress():
    """
    Poll the progress_queue and update UI elements accordingly.
    Scheduled repeatedly on the main thread.
    """
    try:
        while not progress_queue.empty():
            d = progress_queue.get_nowait()
            # d is a dict from yt-dlp
            status = d.get("status")
            if status == "downloading":
                # percent is present in _percent_str for most extractors
                percent_str = d.get("_percent_str", "0.0%").strip()
                try:
                    percent = float(percent_str.replace('%', '').strip())
                except Exception:
                    percent = 0.0
                # Update progress bar and status
                progress_var.set(min(max(percent, 0), 100))
                filename = d.get("filename") or d.get("info_dict", {}).get("title", "Downloading")
                status_text.set(f"Downloading: {os.path.basename(filename)} ({percent_str})")
            elif status == "finished":
                status_text.set("File finished: " + os.path.basename(d.get("filename", "Unknown")))
                progress_var.set(100)
            elif status == "error":
                status_text.set("Error: " + d.get("error", "Unknown"))
                progress_var.set(0)
                # Re-enable buttons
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
                # generic message
                msg = d.get("message") or str(d)
                status_text.set(msg)
    except Exception as e:
        status_text.set("Poll error: " + str(e))
    finally:
        # schedule next poll
        root.after(300, poll_progress)

# ----------------------------
# UI Actions
# ----------------------------
def choose_directory():
    folder = filedialog.askdirectory()
    if folder:
        dest_var.set(folder)

def start_download():
    """
    Triggered when user clicks Download. Interprets input, lets user confirm platform if username-only,
    then starts run_download in a separate thread.
    """
    global download_thread, stop_requested

    user_input = url_entry.get().strip()
    destination = dest_var.get().strip()
    naming_choice = naming_var.get()

    if not user_input:
        messagebox.showerror("Error", "Please enter a profile/username or full profile URL.")
        return
    if not destination:
        messagebox.showerror("Error", "Please choose a destination folder.")
        return

    parsed = normalize_input(user_input)
    if parsed is None:
        messagebox.showerror("Error", "Input not recognized.")
        return

    # Decide final target URL and platform
    target_platform = None
    target_url = None
    download_mode = "auto"  # "single" or "profile" or "auto"

    if parsed.get("platform") == "username":
        # Ask user to pick a platform via a small modal window
        def on_pick(p):
            nonlocal target_platform, target_url, pick_win
            target_platform = p
            target_url = parsed["candidates"].get(p)
            pick_win.destroy()

        pick_win = ctk.CTkToplevel(root)
        pick_win.title("Pick Platform")
        pick_win.geometry("360x260")
        pick_win.grab_set()
        ctk.CTkLabel(pick_win, text=f"Username detected: @{parsed['username']}\nChoose platform to download from:", 
                     wraplength=340).pack(pady=12)
        btn_frame = ctk.CTkFrame(pick_win)
        btn_frame.pack(pady=8, padx=6, fill="x")
        platforms = ["tiktok", "douyin", "instagram", "facebook", "youtube_channel_guess"]
        for p in platforms:
            display = p.replace("_", " ").title()
            ctk.CTkButton(btn_frame, text=display, width=140, height=36,
                          command=lambda p=p: on_pick(p)).pack(pady=6, padx=6)
        root.wait_window(pick_win)
        if not target_url:
            status_text.set("Download cancelled.")
            return
        if target_platform == "youtube_channel_guess":
            target_platform = "youtube"
    else:
        target_platform = parsed.get("platform")
        target_url = parsed.get("url")

    # If platform is Douyin, check if it's a profile or video
    extra_opts = {}
    if target_platform == "douyin":
        # If the user entered a profile URL (or we detected one), ask if they want all videos.
        if is_douyin_profile_url(target_url):
            # Confirm: download all videos from this profile?
            if messagebox.askyesno("Douyin profile detected", "This looks like a Douyin user profile. Do you want to download ALL videos from this profile? (Yes = all videos, No = try to extract a single video)"):
                download_mode = "profile"
            else:
                download_mode = "single"
        else:
            # Not a clear profile URL: try to see if we can extract a video id from it
            vid = extract_douyin_video_id(target_url)
            if vid:
                download_mode = "single"
                target_url = f"https://www.douyin.com/video/{vid}"
            else:
                # unknown / search result — inform the user
                messagebox.showerror("Unrecognized Douyin URL", "The Douyin link provided does not look like a video or user profile. Please paste a direct video link (https://www.douyin.com/video/...) or a user profile link (https://www.douyin.com/user/...)")
                return

        # Douyin often requires cookies to access content. Check for cookies.txt
        cookies_path = os.path.join(os.getcwd(), "cookies.txt")
        if os.path.exists(cookies_path):
            extra_opts['cookiefile'] = cookies_path
        else:
            # Warn user but allow them to proceed. Many Douyin downloads will fail without cookies.
            if download_mode == "profile":
                # profile downloads are unlikely to work without cookies
                if not messagebox.askyesno("Douyin cookies missing", "cookies.txt not found. Douyin profile downloads typically require cookies to work. Continue anyway?"):
                    return
            else:
                # single video: still warn but allow
                if not messagebox.askyesno("Douyin cookies missing", "cookies.txt not found. Some Douyin videos require cookies to download. Continue anyway?"):
                    return

        # Optionally add geo_bypass or other small tweaks
        extra_opts.update({'geo_bypass': True})

    # For other platforms you can add platform-specific opts here
    # Example: TikTok may sometimes require cookies; we leave defaults

    # If Douyin profile -> use profile URL (yt-dlp will iterate videos)
    # If Douyin single -> ensure it's a /video/<id> link
    if target_platform == "douyin" and download_mode == "single":
        # If user pasted something messy, fix it
        fixed = fix_douyin_video_url(target_url)
        if fixed:
            target_url = fixed
        else:
            messagebox.showerror("Error", "Couldn't extract a Douyin video ID from the provided link.")
            return

    if target_platform == "douyin" and download_mode == "profile":
        # Use the profile URL directly (it may work with cookies)
        # target_url is already the profile link
        pass

    # Final sanity check
    if target_platform == "unknown" or not target_url:
        messagebox.showerror("Error", "Platform not recognized. Try a full profile URL or prefix username with @.")
        return

    # Disable UI controls and start background thread
    download_btn.configure(state="disabled")
    stop_btn.configure(state="normal")
    status_text.set(f"Starting download from {target_platform} ...")
    progress_var.set(0)

    # Start thread with naming choice passed
    download_thread = threading.Thread(target=run_download, args=(target_url, destination, naming_choice, extra_opts), daemon=True)
    download_thread.start()

def stop_download():
    """
    Request stop: set flag so hook raises exception and the download cancels.
    """
    global stop_requested
    if messagebox.askyesno("Stop download", "Are you sure you want to stop the download?"):
        stop_requested = True
        status_text.set("Stopping download...")
    else:
        return

# ----------------------------
# Build GUI (customtkinter)
# ----------------------------
root = ctk.CTk()
root.title("SVB Tool — Multi-platform Downloader")
root.geometry("920x560")
root.resizable(True, True)

# Top frame: Title + background (optional)
top_frame = ctk.CTkFrame(root)
top_frame.pack(fill="x", padx=12, pady=12)

title = ctk.CTkLabel(top_frame, text="SVB Tool — Multi-platform Downloader", font=ctk.CTkFont(size=20, weight="bold"))
title.pack(side="left", padx=6)

# Center frame: controls and options
center = ctk.CTkFrame(root)
center.pack(expand=True, fill="both", padx=12, pady=(0,12))

# Left column: Inputs
left_col = ctk.CTkFrame(center)
left_col.grid(row=0, column=0, sticky="nsew", padx=(12,6), pady=12)
center.grid_columnconfigure(0, weight=1)
center.grid_columnconfigure(1, weight=1)

ctk.CTkLabel(left_col, text="Enter profile URL or @username:", anchor="w").pack(padx=10, pady=(10,4), fill="x")
url_entry = ctk.CTkEntry(left_col, width=520)
url_entry.pack(padx=10, pady=(0,8), fill="x")

ctk.CTkLabel(left_col, text="Destination folder:", anchor="w").pack(padx=10, pady=(8,4), fill="x")
dest_var = tk.StringVar(value=os.path.expanduser("~/Downloads"))
dest_entry = ctk.CTkEntry(left_col, textvariable=dest_var, width=420, state="normal")
dest_entry.pack(padx=10, pady=(0,6), fill="x")

browse_btn = ctk.CTkButton(left_col, text="Browse", command=choose_directory, width=120)
browse_btn.pack(padx=10, pady=(0,12), anchor="w")

# Naming choice: A / B / C
ctk.CTkLabel(left_col, text="Filename / folder naming (choose A/B/C):", anchor="w").pack(padx=10, pady=(6,4), fill="x")
naming_var = tk.StringVar(value="C")
naming_frame = ctk.CTkFrame(left_col)
naming_frame.pack(padx=10, pady=(0,8), fill="x")
ctk.CTkRadioButton(naming_frame, text="A: /douyin/<username>/<title>", variable=naming_var, value="A").pack(anchor="w", padx=6, pady=4)
ctk.CTkRadioButton(naming_frame, text="B: /douyin/<video_id>.ext", variable=naming_var, value="B").pack(anchor="w", padx=6, pady=4)
ctk.CTkRadioButton(naming_frame, text="C: default extractor/uploader/title", variable=naming_var, value="C").pack(anchor="w", padx=6, pady=4)

# Buttons
download_btn = ctk.CTkButton(left_col, text="Download", command=start_download, width=160, height=44)
download_btn.pack(padx=10, pady=(6,8), anchor="w")

stop_btn = ctk.CTkButton(left_col, text="Stop", command=stop_download, width=120, height=40, state="disabled")
stop_btn.pack(padx=10, pady=(0,6), anchor="w")

# Right column: Progress and Info
right_col = ctk.CTkFrame(center)
right_col.grid(row=0, column=1, sticky="nsew", padx=(6,12), pady=12)

ctk.CTkLabel(right_col, text="Progress", anchor="w").pack(padx=12, pady=(8,6), fill="x")

progress_var = tk.DoubleVar(value=0.0)
progress_bar = Progressbar(right_col, orient="horizontal", length=420, mode="determinate", variable=progress_var, maximum=100)
progress_bar.pack(padx=12, pady=(4,12))

status_text = tk.StringVar(value="Idle")
status_label = ctk.CTkLabel(right_col, textvariable=status_text, anchor="w", wraplength=420)
status_label.pack(padx=12, pady=(6,12), fill="x")

# Optional: small notes / help
help_text = ("Supported: YouTube, TikTok, Douyin, Instagram, Facebook.\n"
             "Enter a full profile/video URL or @username. If you enter a username only, you'll be asked which platform to target.\n\n"
             "IMPORTANT: For Douyin profile downloads and some Douyin videos you MUST provide cookies.txt in the script folder.\n"
             "Get cookies via a browser extension and save as cookies.txt next to this script.")
ctk.CTkLabel(right_col, text=help_text, anchor="w", wraplength=420, fg_color="transparent").pack(padx=12, pady=(6,12))

# Footer: credit / instructions
footer = ctk.CTkFrame(root)
footer.pack(fill="x", padx=12, pady=(0,12))
ctk.CTkLabel(footer, text="Make sure yt-dlp is up-to-date. For private/protected content you may need cookies/login.", anchor="w").pack(padx=8, pady=6, side="left")

# Wire UI polling for progress queue
root.after(300, poll_progress)

# Start the GUI mainloop
root.mainloop()

#!/usr/bin/env python3
"""
FitGirl Multi-Part Downloader v4.0 (FuckingFast & DataNodes Ultra)
Features:
- 1-by-1 Sequential Auto-Grab: Resolves links one at a time in the foreground so Cloudflare
  Turnstile never fails on background tabs! Auto-advances through the whole link list.
- Dual-Channel Bridge: Receives direct URLs via GM_xmlhttpRequest on localhost:18999
  AND auto-catches via GM_setClipboard.
- Smart URL Filter: Distinguishes filehoster webpages from real direct download links.
- Persistent Sessions: Auto-saves queue to downloads_state.json across PC restarts.
- Multi-Day Resume: Seamless HTTP Range resume from exact byte.
- "Refresh Expired Link": Update links for parts that expired after 24h without lost bytes.
- Right-click per-part controls: Start, Pause, Refresh Link, Restart, Delete.
"""

import os
import sys
import time
import math
import json
import queue
import re
import urllib.request
import urllib.error
import urllib.parse
import http.server
import ssl
import threading
import concurrent.futures
import webbrowser
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

# Bypass SSL verify issues if any system certs are outdated
SSL_CTX = ssl._create_unverified_context()

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "downloads_state.json")


def format_size(bytes_val):
    if bytes_val <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = int(math.floor(math.log(bytes_val, 1024)))
    p = math.pow(1024, i)
    s = round(bytes_val / p, 2)
    return f"{s} {units[i]}"


def format_speed(bytes_per_sec):
    return f"{format_size(bytes_per_sec)}/s"


def format_time(seconds):
    if seconds <= 0 or math.isinf(seconds):
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def is_direct_download_url(url):
    """
    Returns True ONLY if URL is an actual downloadable file URL.
    Returns False if it's a filehoster webpage (like datanodes.to/... or fuckingfast.co/...).
    """
    u = url.strip().lower()
    if "datanodes.to/" in u:
        if "/d/" in u or "/download/" in u or "sig=" in u:
            return True
        return False
    if "fuckingfast.co/" in u:
        if "dl.fuckingfast.co" in u or "/download" in u or "/dl/" in u:
            return True
        return False
    return True


def _extract_filename_from_headers_or_url(headers, url, fallback_id=1):
    if headers:
        disp = headers.get("Content-Disposition")
        if disp:
            m = re.search(r'filename\*?=(?:UTF-8\'\')?\"?([^\";]+)\"?', disp)
            if m:
                real_fname = urllib.parse.unquote(m.group(1).strip("\"' "))
                if real_fname:
                    return real_fname

    parsed = urllib.parse.urlparse(url)
    if parsed.fragment:
        clean_frag = urllib.parse.unquote(parsed.fragment)
        if any(clean_frag.lower().endswith(ext) for ext in [".rar", ".zip", ".7z", ".bin", ".iso", ".exe", ".001", ".002", ".003", ".004", ".005", ".doi"]):
            return os.path.basename(clean_frag)

    clean_url = url.split("?")[0].split("#")[0]
    name = os.path.basename(clean_url)
    if name and len(name) <= 150 and "." in name:
        return urllib.parse.unquote(name)
    return f"part_{fallback_id}.rar"


def fetch_link_metadata(url, index=1):
    """Fetch filename, size, and availability for a direct download URL."""
    url = url.strip()
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    if "fuckingfast.co" in url.lower():
        headers["Referer"] = "https://fuckingfast.co/"
    else:
        headers["Referer"] = url

    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, method=method)
            for k, v in headers.items():
                req.add_header(k, v)
            if method == "GET":
                req.add_header("Range", "bytes=0-0")

            with urllib.request.urlopen(req, context=SSL_CTX, timeout=15) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype and not url.lower().endswith(".html"):
                    return {
                        "index": index,
                        "url": url,
                        "filename": _extract_filename_from_headers_or_url(resp.headers, url, index),
                        "size": 0,
                        "status": "❌ Webpage / Not Direct File",
                        "ok": False,
                    }

                total_size = 0
                crange = resp.headers.get("Content-Range")
                if crange and "/" in crange:
                    try:
                        total_size = int(crange.split("/")[-1].strip())
                    except ValueError:
                        total_size = 0
                if total_size == 0:
                    clen = resp.headers.get("Content-Length")
                    if clen:
                        try:
                            total_size = int(clen)
                        except ValueError:
                            total_size = 0

                fname = _extract_filename_from_headers_or_url(resp.headers, url, index)
                if method == "HEAD" and (not resp.headers.get("Content-Disposition") or total_size == 0):
                    # Try GET with Range 0-0 to see if server gives full headers
                    continue

                return {
                    "index": index,
                    "url": url,
                    "filename": fname,
                    "size": total_size,
                    "status": "✅ Ready",
                    "ok": True,
                }
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405, 501):
                continue
            if e.code == 404:
                return {
                    "index": index,
                    "url": url,
                    "filename": _extract_filename_from_headers_or_url(None, url, index),
                    "size": 0,
                    "status": "❌ 404 Not Found",
                    "ok": False,
                }
            return {
                "index": index,
                "url": url,
                "filename": _extract_filename_from_headers_or_url(None, url, index),
                "size": 0,
                "status": f"❌ HTTP {e.code}",
                "ok": False,
            }
        except Exception as e:
            if method == "HEAD":
                continue
            return {
                "index": index,
                "url": url,
                "filename": _extract_filename_from_headers_or_url(None, url, index),
                "size": 0,
                "status": f"❌ Error: {str(e)[:25]}",
                "ok": False,
            }

    return {
        "index": index,
        "url": url,
        "filename": _extract_filename_from_headers_or_url(None, url, index),
        "size": 0,
        "status": "❌ Check Failed",
        "ok": False,
    }


class DownloadItem:
    def __init__(self, item_id, url, destination_folder, filename=None, total_size=0, downloaded_size=0, status="Queued"):
        self.item_id = item_id
        self.url = url
        self.destination_folder = destination_folder
        self.filename = filename if filename else self._guess_filename(url)
        self.filepath = os.path.join(destination_folder, self.filename)
        self.status = status
        self.total_size = total_size
        self.downloaded_size = downloaded_size
        self.speed = 0
        self.eta = 0
        self.retries = 0
        self.max_retries = 5
        self.error_msg = ""
        self.stop_requested = False
        self.current_response = None

    def _guess_filename(self, url):
        parsed = urllib.parse.urlparse(url)
        if parsed.fragment:
            clean_frag = urllib.parse.unquote(parsed.fragment)
            if any(clean_frag.lower().endswith(ext) for ext in [".rar", ".zip", ".7z", ".bin", ".iso", ".exe", ".001", ".002", ".003", ".004", ".005", ".doi"]):
                return os.path.basename(clean_frag)
        clean_url = url.split("?")[0].split("#")[0]
        name = os.path.basename(clean_url)
        if not name or len(name) > 150 or "." not in name:
            name = f"part_{self.item_id}.rar"
        name = urllib.parse.unquote(name)
        return name

    def cancel(self):
        self.stop_requested = True
        self.speed = 0
        self.eta = 0
        if self.current_response:
            try:
                self.current_response.close()
            except Exception:
                pass

    def to_dict(self):
        return {
            "item_id": self.item_id,
            "url": self.url,
            "destination_folder": self.destination_folder,
            "filename": self.filename,
            "filepath": self.filepath,
            "status": "Paused" if self.status in ("Downloading", "Queued", "Retrying") else self.status,
            "total_size": self.total_size,
            "downloaded_size": self.downloaded_size
        }


class DownloadManager:
    def __init__(self, max_concurrent=2):
        self.max_concurrent = max_concurrent
        self.items = []
        self.active_threads = {}
        self.lock = threading.Lock()
        self.is_running = True

    def add_url(self, url, dest_dir, filename=None, total_size=0):
        with self.lock:
            for existing in self.items:
                if existing.url == url.strip():
                    if filename and existing.filename.startswith("part_"):
                        existing.filename = filename
                        existing.filepath = os.path.join(existing.destination_folder, filename)
                    if total_size and existing.total_size == 0:
                        existing.total_size = total_size
                    return existing

            item_id = max((it.item_id for it in self.items), default=0) + 1
            item = DownloadItem(item_id, url.strip(), dest_dir, filename=filename, total_size=total_size)
            self.items.append(item)
            self.save_state()
            return item

    def get_item(self, item_id):
        with self.lock:
            for item in self.items:
                if item.item_id == item_id:
                    return item
        return None

    def start_single_item(self, item_id, on_update_callback):
        with self.lock:
            item = None
            for it in self.items:
                if it.item_id == item_id:
                    item = it
                    break
            if not item:
                return

            if item.item_id not in self.active_threads:
                item.stop_requested = False
                item.status = "Queued"
                t = threading.Thread(
                    target=self._download_worker,
                    args=(item, on_update_callback),
                    daemon=True
                )
                self.active_threads[item.item_id] = t
                t.start()
                if on_update_callback:
                    on_update_callback(item)

    def pause_single_item(self, item_id, on_update_callback):
        with self.lock:
            for it in self.items:
                if it.item_id == item_id:
                    it.status = "Paused"
                    it.cancel()
                    if on_update_callback:
                        on_update_callback(it)
                    break
        self.save_state()

    def update_item_url(self, item_id, new_url, on_update_callback):
        with self.lock:
            for it in self.items:
                if it.item_id == item_id:
                    it.url = new_url.strip()
                    it.status = "Queued"
                    it.retries = 0
                    it.error_msg = ""
                    it.stop_requested = False
                    if on_update_callback:
                        on_update_callback(it)
                    break
        self.save_state()
        self.start_single_item(item_id, on_update_callback)

    def remove_item(self, item_id, delete_disk_file=False):
        with self.lock:
            target_item = None
            for it in self.items:
                if it.item_id == item_id:
                    target_item = it
                    break

            if target_item:
                target_item.cancel()
                if target_item.item_id in self.active_threads:
                    del self.active_threads[target_item.item_id]

                if delete_disk_file and os.path.exists(target_item.filepath):
                    try:
                        os.remove(target_item.filepath)
                    except Exception:
                        pass

                self.items.remove(target_item)
                self.save_state()
                return True
        return False

    def restart_single_item(self, item_id, on_update_callback):
        with self.lock:
            target_item = None
            for it in self.items:
                if it.item_id == item_id:
                    target_item = it
                    break
            if target_item:
                target_item.cancel()
                if os.path.exists(target_item.filepath):
                    try:
                        os.remove(target_item.filepath)
                    except Exception:
                        pass
                target_item.downloaded_size = 0
                target_item.total_size = 0
                target_item.speed = 0
                target_item.eta = 0
                target_item.retries = 0
                target_item.stop_requested = False
                target_item.status = "Queued"
                if on_update_callback:
                    on_update_callback(target_item)

        self.save_state()
        self.start_single_item(item_id, on_update_callback)

    def resume_all(self, on_update_callback):
        self.is_running = True
        with self.lock:
            for item in self.items:
                if item.status == "Paused":
                    item.status = "Queued"
                    item.stop_requested = False
                    if on_update_callback:
                        on_update_callback(item)
        self.start_next_downloads(on_update_callback)

    def start_next_downloads(self, on_update_callback):
        if not self.is_running:
            return

        with self.lock:
            active_count = len(self.active_threads)
            if active_count >= self.max_concurrent:
                return

            for item in self.items:
                if item.status in ("Queued", "Retrying") and item.item_id not in self.active_threads:
                    item.stop_requested = False
                    t = threading.Thread(
                        target=self._download_worker,
                        args=(item, on_update_callback),
                        daemon=True
                    )
                    self.active_threads[item.item_id] = t
                    t.start()
                    active_count += 1
                    if active_count >= self.max_concurrent:
                        break

    def retry_failed(self, on_update_callback):
        self.is_running = True
        with self.lock:
            for item in self.items:
                if item.status.startswith("Failed") or "Not Found" in item.status or item.status == "Paused":
                    item.status = "Queued"
                    item.retries = 0
                    item.stop_requested = False
                    item.error_msg = ""
        self.start_next_downloads(on_update_callback)

    def pause_all(self, on_update_callback=None):
        self.is_running = False
        with self.lock:
            for item in self.items:
                if item.status not in ("Completed",):
                    item.status = "Paused"
                    item.cancel()
                    if on_update_callback:
                        on_update_callback(item)
        self.save_state()

    def clear_completed_or_invalid(self):
        with self.lock:
            kept = []
            for item in self.items:
                if item.status == "Completed":
                    continue
                if not is_direct_download_url(item.url):
                    item.cancel()
                    continue
                kept.append(item)
            self.items = kept
            self.save_state()

    def save_state(self):
        try:
            data = [item.to_dict() for item in self.items if is_direct_download_url(item.url)]
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print("Error saving state:", e)

    def load_state(self):
        if not os.path.exists(STATE_FILE):
            return

        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)

            seen_ids = set()
            self.items = []
            for d in data:
                url = d.get("url", "")
                item_id = d.get("item_id")
                if not item_id or item_id in seen_ids:
                    continue
                if not is_direct_download_url(url):
                    continue

                seen_ids.add(item_id)
                actual_bytes = 0
                fpath = d.get("filepath", "")
                if os.path.exists(fpath):
                    actual_bytes = os.path.getsize(fpath)

                total_sz = d.get("total_size", 0)
                status = d.get("status", "Paused")
                if total_sz > 0 and actual_bytes >= total_sz:
                    status = "Completed"
                elif status == "Downloading":
                    status = "Paused"

                item = DownloadItem(
                    item_id=item_id,
                    url=url,
                    destination_folder=d.get("destination_folder", ""),
                    filename=d.get("filename"),
                    total_size=total_sz,
                    downloaded_size=actual_bytes,
                    status=status
                )
                self.items.append(item)
        except Exception as e:
            print("Error loading state:", e)

    def _download_worker(self, item, on_update):
        item.status = "Downloading"
        item.stop_requested = False
        chunk_size = 1024 * 64

        while item.retries <= item.max_retries and not item.stop_requested:
            try:
                existing_bytes = 0
                if os.path.exists(item.filepath):
                    existing_bytes = os.path.getsize(item.filepath)

                req = urllib.request.Request(item.url)
                req.add_header("User-Agent", DEFAULT_USER_AGENT)
                if "fuckingfast.co" in item.url:
                    req.add_header("Referer", "https://fuckingfast.co/")
                else:
                    req.add_header("Referer", item.url)

                if existing_bytes > 0:
                    req.add_header("Range", f"bytes={existing_bytes}-")

                with urllib.request.urlopen(req, context=SSL_CTX, timeout=25) as response:
                    item.current_response = response

                    content_type = response.headers.get("Content-Type", "").lower()
                    if "text/html" in content_type and not item.url.endswith(".html"):
                        first_chunk = response.read(2048).decode("utf-8", errors="ignore").lower()
                        if any(phrase in first_chunk for phrase in ["not found", "deleted", "removed", "does not exist", "404"]):
                            item.status = "❌ File Not Found (Deleted)"
                            item.error_msg = "Server reported: File Not Found or Deleted."
                        else:
                            item.status = "Failed (Webpage URL, not direct file)"
                            item.error_msg = "Received HTML page. This is a webpage link, not a direct file link."
                        item.speed = 0
                        item.eta = 0
                        if on_update:
                            on_update(item)
                        break

                    disp = response.headers.get("Content-Disposition")
                    if disp:
                        m = re.search(r'filename\*?=(?:UTF-8\'\')?\"?([^\";]+)\"?', disp)
                        if m:
                            real_fname = m.group(1).strip("\"' ")
                            if real_fname:
                                item.filename = real_fname
                                item.filepath = os.path.join(item.destination_folder, real_fname)

                    content_length = response.headers.get("Content-Length")
                    if content_length:
                        if response.status == 206:
                            item.total_size = existing_bytes + int(content_length)
                        else:
                            item.total_size = int(content_length)
                            existing_bytes = 0
                    else:
                        item.total_size = existing_bytes

                    mode = "ab" if existing_bytes > 0 else "wb"
                    item.downloaded_size = existing_bytes

                    if item.total_size > 0 and item.downloaded_size >= item.total_size:
                        item.status = "Completed"
                        break

                    start_time = time.time()
                    bytes_since_check = 0
                    last_check_time = start_time
                    last_save_time = start_time

                    with open(item.filepath, mode) as f:
                        while not item.stop_requested:
                            chunk = response.read(chunk_size)
                            if not chunk:
                                break

                            f.write(chunk)
                            item.downloaded_size += len(chunk)
                            bytes_since_check += len(chunk)

                            now = time.time()
                            elapsed = now - last_check_time
                            if elapsed >= 0.5:
                                item.speed = bytes_since_check / elapsed
                                bytes_since_check = 0
                                last_check_time = now
                                if item.speed > 0 and item.total_size > item.downloaded_size:
                                    item.eta = (item.total_size - item.downloaded_size) / item.speed
                                else:
                                    item.eta = 0
                                if on_update:
                                    on_update(item)

                            if now - last_save_time >= 10:
                                last_save_time = now
                                self.save_state()

                if item.stop_requested:
                    item.status = "Paused"
                    item.speed = 0
                    item.eta = 0
                    break

                item.status = "Completed"
                item.speed = 0
                item.eta = 0
                break

            except urllib.error.HTTPError as e:
                item.current_response = None
                if e.code == 404:
                    item.status = "❌ File Not Found (Deleted)"
                    item.error_msg = f"HTTP 404: File not found or removed on server."
                    item.speed = 0
                    item.eta = 0
                    break
                elif e.code in (401, 403, 410):
                    item.status = "Failed (Link Expired - Right Click to Refresh)"
                    item.error_msg = f"HTTP {e.code}: Direct link expired. Right-click and choose 'Refresh / Update Link'."
                    item.speed = 0
                    item.eta = 0
                    break
                else:
                    item.retries += 1
                    item.error_msg = str(e)

            except Exception as e:
                item.current_response = None
                if item.stop_requested:
                    item.status = "Paused"
                    item.speed = 0
                    item.eta = 0
                    break

                item.retries += 1
                item.error_msg = str(e)
                if item.retries <= item.max_retries and not item.stop_requested:
                    item.status = f"Retrying ({item.retries}/{item.max_retries})"
                    if on_update:
                        on_update(item)
                    for _ in range(30):
                        if item.stop_requested:
                            item.status = "Paused"
                            item.speed = 0
                            item.eta = 0
                            break
                        time.sleep(0.1)
                else:
                    item.status = "Failed"
                    item.speed = 0
                    item.eta = 0
                    break

        item.current_response = None
        with self.lock:
            if item.item_id in self.active_threads:
                del self.active_threads[item.item_id]

        self.save_state()

        if on_update:
            on_update(item)

        if self.is_running and not item.stop_requested:
            self.start_next_downloads(on_update)


class LocalBridgeHandler(http.server.BaseHTTPRequestHandler):
    """Local HTTP bridge for Safari/Chrome userscripts to send direct links straight to this tool."""
    gui_instance = None

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            url = self.rfile.read(length).decode('utf-8').strip()
            if url and LocalBridgeHandler.gui_instance:
                LocalBridgeHandler.gui_instance.handle_bridge_url(url)

            self.send_response(200)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Allow-Private-Network', 'true')
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'OK')
        except Exception:
            pass

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', '*')
        self.send_header('Access-Control-Allow-Private-Network', 'true')
        self.end_headers()

    def log_message(self, format, *args):
        pass


class FitGirlDownloaderGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("FitGirl Multi-Part Downloader v4.0 (FuckingFast & DataNodes Ultra) (1-by-1 Cloudflare Safe Auto-Grab)")
        self.root.geometry("940x670")
        self.root.minsize(860, 520)

        # Apply Modern Dark Theme colors
        self.bg_dark = "#1e1e2e"
        self.bg_card = "#252538"
        self.bg_entry = "#181825"
        self.fg_text = "#cdd6f4"
        self.fg_sub = "#a6adc8"
        self.accent_blue = "#89b4fa"
        self.accent_green = "#a6e3a1"
        self.accent_red = "#f38ba8"
        self.accent_yellow = "#f9e2af"
        self.accent_purple = "#cba6f7"

        self.root.configure(bg=self.bg_dark)

        # State
        default_dir = os.path.join(os.path.expanduser("~"), "Downloads", "FitGirl_Games")
        os.makedirs(default_dir, exist_ok=True)
        self.dest_dir_var = tk.StringVar(value=default_dir)
        self.concurrent_var = tk.IntVar(value=2)
        self.manager = DownloadManager(max_concurrent=self.concurrent_var.get())

        self.clipboard_watch_active = tk.BooleanVar(value=True)
        self.last_clipboard_val = ""
        self.selected_item_id = None
        self.selected_item_ids = []

        self._build_ui()
        self._build_context_menu()
        self._load_saved_session()
        self._start_clipboard_watcher()
        self._start_bridge_server()

        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)

    def _start_bridge_server(self):
        LocalBridgeHandler.gui_instance = self
        try:
            self.bridge_server = http.server.HTTPServer(('127.0.0.1', 18999), LocalBridgeHandler)
            t = threading.Thread(target=self.bridge_server.serve_forever, daemon=True)
            t.start()
        except Exception as e:
            print("Local bridge listener status:", e)

    def handle_bridge_url(self, payload):
        self.root.after(0, self._process_bridge_payload, payload)

    def _process_bridge_payload(self, payload):
        if payload.startswith("DEAD_LINK:"):
            data = payload[len("DEAD_LINK:"):].strip()
            parts = data.split(":::")
            dead_url = parts[0].strip()
            dead_filename = parts[1].strip() if len(parts) > 1 else os.path.basename(dead_url)

            dest_dir = self.dest_dir_var.get()
            item = self.manager.add_url(dead_url, dest_dir)
            if dead_filename and dead_filename != "unknown_part.rar":
                item.filename = dead_filename
                item.filepath = os.path.join(dest_dir, dead_filename)
            item.status = "❌ File Not Found (Deleted)"
            item.error_msg = "The file is missing or deleted on the file hoster."

            item_id_str = str(item.item_id)
            if not self.tree.exists(item_id_str):
                self.tree.insert(
                    "",
                    tk.END,
                    iid=item_id_str,
                    values=(
                        item.item_id,
                        item.filename,
                        "-",
                        "0%",
                        "-",
                        "--:--",
                        item.status
                    ),
                    tags=("file_not_found",)
                )
            else:
                self._sync_tree_item(item)

            self.status_bar.config(text=f"❌ Dead Link: {item.filename[:45]}")
            return

        self._add_single_url_from_bridge(payload)

    def _add_single_url_from_bridge(self, url):
        # ONLY accept real direct download URLs into the queue!
        if (url.startswith("http://") or url.startswith("https://")) and is_direct_download_url(url):
            dest_dir = self.dest_dir_var.get()
            item = self.manager.add_url(url, dest_dir)
            item_id_str = str(item.item_id)
            if not self.tree.exists(item_id_str):
                self.tree.insert(
                    "",
                    tk.END,
                    iid=item_id_str,
                    values=(
                        item.item_id,
                        item.filename,
                        "0 B",
                        "0%",
                        "-",
                        "--:--",
                        item.status
                    ),
                    tags=("queued",)
                )
                self.status_bar.config(
                    text=f"🚀 Direct file received: {item.filename[:45]}"
                )
                self.manager.start_next_downloads(self._on_item_update)

    def _load_saved_session(self):
        self.manager.load_state()
        for item in self.manager.items:
            item_id_str = str(item.item_id)
            if self.tree.exists(item_id_str):
                continue
            prog_pct = 0
            if item.total_size > 0:
                prog_pct = int((item.downloaded_size / item.total_size) * 100)

            size_str = (
                f"{format_size(item.downloaded_size)} / {format_size(item.total_size)}"
                if item.total_size > 0
                else format_size(item.downloaded_size)
            )

            tag = "queued"
            if "File Not Found" in item.status or "404" in item.status:
                tag = "file_not_found"
            elif "Failed" in item.status:
                tag = "failed"
            elif item.status == "Completed":
                tag = "completed"
            elif item.status == "Paused":
                tag = "paused"

            self.tree.insert(
                "",
                tk.END,
                iid=item_id_str,
                values=(
                    item.item_id,
                    item.filename,
                    size_str,
                    f"{prog_pct}%",
                    "-",
                    "--:--",
                    item.status
                ),
                tags=(tag,)
            )

        if self.manager.items:
            self.status_bar.config(
                text=f"Restored {len(self.manager.items)} parts from previous session. Hit 'Start / Resume All' to continue!"
            )

    def _on_window_close(self):
        self.manager.pause_all()
        self.manager.save_state()
        self.root.destroy()

    def _build_ui(self):
        header = tk.Frame(self.root, bg=self.bg_dark, pady=10, padx=15)
        header.pack(fill=tk.X)

        title_lbl = tk.Label(
            header,
            text="⚡ FitGirl Multi-Part Downloader",
            font=("Helvetica", 16, "bold"),
            bg=self.bg_dark,
            fg=self.accent_blue
        )
        title_lbl.pack(side=tk.LEFT)

        sub_lbl = tk.Label(
            header,
            text="Multi-Part Queue | Multi-Day Resume",
            font=("Helvetica", 9),
            bg=self.bg_dark,
            fg=self.accent_green
        )
        sub_lbl.pack(side=tk.LEFT, padx=12, pady=3)

        open_folder_btn = tk.Button(
            header,
            text="📂 Open Download Folder",
            font=("Helvetica", 9, "bold"),
            bg="#313244",
            fg=self.accent_blue,
            relief=tk.FLAT,
            command=self._open_dest_folder
        )
        open_folder_btn.pack(side=tk.RIGHT)

        folder_frame = tk.Frame(self.root, bg=self.bg_card, padx=12, pady=10)
        folder_frame.pack(fill=tk.X, padx=15, pady=(0, 10))

        tk.Label(
            folder_frame,
            text="Save Folder:",
            font=("Helvetica", 10, "bold"),
            bg=self.bg_card,
            fg=self.fg_text
        ).pack(side=tk.LEFT)

        folder_entry = tk.Entry(
            folder_frame,
            textvariable=self.dest_dir_var,
            font=("Helvetica", 10),
            bg=self.bg_entry,
            fg=self.fg_text,
            insertbackground=self.fg_text,
            relief=tk.FLAT
        )
        folder_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)

        browse_btn = tk.Button(
            folder_frame,
            text="📁 Browse",
            font=("Helvetica", 9, "bold"),
            bg=self.bg_entry,
            fg=self.accent_blue,
            relief=tk.FLAT,
            command=self._browse_folder
        )
        browse_btn.pack(side=tk.LEFT)

        input_frame = tk.Frame(self.root, bg=self.bg_card, padx=12, pady=10)
        input_frame.pack(fill=tk.X, padx=15, pady=(0, 10))

        lbl_input = tk.Label(
            input_frame,
            text="Download Links (Paste links here -> click 'Check Links' to pick parts, or 'Start / Resume All'):",
            font=("Helvetica", 10, "bold"),
            bg=self.bg_card,
            fg=self.fg_text
        )
        lbl_input.pack(anchor=tk.W)

        self.txt_links = tk.Text(
            input_frame,
            height=3,
            font=("Courier", 10),
            bg=self.bg_entry,
            fg=self.fg_text,
            insertbackground=self.fg_text,
            relief=tk.FLAT
        )
        self.txt_links.pack(fill=tk.X, pady=6)

        ctrl_frame = tk.Frame(input_frame, bg=self.bg_card)
        ctrl_frame.pack(fill=tk.X)

        check_btn = tk.Button(
            ctrl_frame,
            text="🔍 Check Links",
            font=("Helvetica", 10, "bold"),
            bg=self.accent_purple,
            fg="#11111b",
            padx=12,
            pady=5,
            relief=tk.FLAT,
            command=self._open_check_links_window
        )
        check_btn.pack(side=tk.LEFT, padx=(0, 8))

        start_btn = tk.Button(
            ctrl_frame,
            text="▶ Start / Resume All",
            font=("Helvetica", 10, "bold"),
            bg="#89b4fa",
            fg="#11111b",
            padx=12,
            pady=5,
            relief=tk.FLAT,
            command=self._start_downloading
        )
        start_btn.pack(side=tk.LEFT, padx=(0, 8))

        pause_btn = tk.Button(
            ctrl_frame,
            text="⏸ Pause All",
            font=("Helvetica", 9, "bold"),
            bg="#f38ba8",
            fg="#11111b",
            padx=10,
            pady=5,
            relief=tk.FLAT,
            command=self._pause_all
        )
        pause_btn.pack(side=tk.LEFT, padx=4)

        retry_btn = tk.Button(
            ctrl_frame,
            text="🔄 Retry Failed",
            font=("Helvetica", 9),
            bg="#313244",
            fg=self.accent_yellow,
            padx=8,
            pady=5,
            relief=tk.FLAT,
            command=self._retry_failed
        )
        retry_btn.pack(side=tk.LEFT, padx=4)

        clean_btn = tk.Button(
            ctrl_frame,
            text="🧹 Clear Finished / Invalid",
            font=("Helvetica", 9),
            bg="#313244",
            fg=self.fg_sub,
            padx=8,
            pady=5,
            relief=tk.FLAT,
            command=self._clean_queue
        )
        clean_btn.pack(side=tk.LEFT, padx=4)

        tk.Label(
            ctrl_frame,
            text="⚡ Simultaneous Downloads (Default 2):",
            font=("Helvetica", 9, "bold"),
            bg=self.bg_card,
            fg=self.accent_blue
        ).pack(side=tk.RIGHT, padx=(10, 4))

        spin_concurrent = tk.Spinbox(
            ctrl_frame,
            from_=1,
            to=5,
            width=3,
            textvariable=self.concurrent_var,
            bg=self.bg_entry,
            fg=self.fg_text,
            relief=tk.FLAT,
            command=self._update_concurrency
        )
        spin_concurrent.pack(side=tk.RIGHT)

        clip_check = tk.Checkbutton(
            ctrl_frame,
            text="📋 Auto-Catch Clipboard",
            variable=self.clipboard_watch_active,
            bg=self.bg_card,
            fg=self.fg_text,
            selectcolor=self.bg_entry,
            activebackground=self.bg_card,
            activeforeground=self.fg_text,
            font=("Helvetica", 9)
        )
        clip_check.pack(side=tk.RIGHT, padx=10)

        table_frame = tk.Frame(self.root, bg=self.bg_card, padx=12, pady=10)
        table_frame.pack(fill=tk.BOTH, expand=True, padx=15, pady=(0, 15))

        tk.Label(
            table_frame,
            text="Direct Downloads Queue (Only real downloadable parts appear here):",
            font=("Helvetica", 10, "bold"),
            bg=self.bg_card,
            fg=self.fg_text
        ).pack(anchor=tk.W, pady=(0, 5))

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Custom.Treeview",
            background=self.bg_entry,
            foreground=self.fg_text,
            fieldbackground=self.bg_entry,
            rowheight=26,
            font=("Helvetica", 9)
        )
        style.configure(
            "Custom.Treeview.Heading",
            background="#313244",
            foreground=self.accent_blue,
            font=("Helvetica", 9, "bold")
        )
        style.map("Custom.Treeview", background=[("selected", "#45475a")])

        columns = ("id", "filename", "size", "progress", "speed", "eta", "status")
        self.tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            style="Custom.Treeview"
        )

        self.tree.heading("id", text="#")
        self.tree.heading("filename", text="File Name")
        self.tree.heading("size", text="Size")
        self.tree.heading("progress", text="Progress")
        self.tree.heading("speed", text="Speed")
        self.tree.heading("eta", text="ETA")
        self.tree.heading("status", text="Status")

        self.tree.column("id", width=35, anchor=tk.CENTER)
        self.tree.column("filename", width=280, anchor=tk.W)
        self.tree.column("size", width=120, anchor=tk.CENTER)
        self.tree.column("progress", width=80, anchor=tk.CENTER)
        self.tree.column("speed", width=90, anchor=tk.CENTER)
        self.tree.column("eta", width=70, anchor=tk.CENTER)
        self.tree.column("status", width=160, anchor=tk.CENTER)

        scrollbar = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.tag_configure("file_not_found", foreground="#f38ba8")
        self.tree.tag_configure("failed", foreground="#f38ba8")
        self.tree.tag_configure("completed", foreground="#a6e3a1")
        self.tree.tag_configure("downloading", foreground="#89b4fa")
        self.tree.tag_configure("paused", foreground="#f9e2af")
        self.tree.tag_configure("queued", foreground="#cdd6f4")

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<Button-3>", self._show_context_menu)
        self.tree.bind("<Button-2>", self._show_context_menu)
        if sys.platform == "darwin":
            self.tree.bind("<Control-Button-1>", self._show_context_menu)

        self.status_bar = tk.Label(
            self.root,
            text="Ready. Paste download links above and click 'Start / Resume All'.",
            bg="#11111b",
            fg=self.fg_sub,
            font=("Helvetica", 9),
            anchor=tk.W,
            padx=10,
            pady=4
        )
        self.status_bar.pack(fill=tk.X, side=tk.BOTTOM)

    def _build_context_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, bg="#2b2d42", fg="#edf2f4", activebackground="#45475a", activeforeground="#89b4fa")
        self.menu.add_command(label="▶ Start / Resume", command=self._action_start_single)
        self.menu.add_command(label="⏸ Pause", command=self._action_pause_single)
        self.menu.add_command(label="🔄 Refresh / Update Expired Link", command=self._action_refresh_link)
        self.menu.add_command(label="🔁 Restart from 0%", command=self._action_restart_single)
        self.menu.add_separator()
        self.menu.add_command(label="📋 Copy Link", command=self._action_copy_link)
        self.menu.add_command(label="📂 Open File in Folder", command=self._action_show_in_folder)
        self.menu.add_separator()
        self.menu.add_command(label="🗑️ Remove from Queue", command=self._action_remove_from_queue)
        self.menu.add_command(label="❌ Delete File & Remove", command=self._action_delete_file_and_remove)

    def _show_context_menu(self, event):
        clicked_row = self.tree.identify_row(event.y)
        selected_rows = list(self.tree.selection())

        if clicked_row:
            if clicked_row not in selected_rows:
                self.tree.selection_set(clicked_row)
                selected_rows = [clicked_row]
        elif not selected_rows:
            return

        self.selected_item_ids = []
        for r in selected_rows:
            try:
                self.selected_item_ids.append(int(r))
            except Exception:
                pass

        if not self.selected_item_ids:
            return

        self.selected_item_id = self.selected_item_ids[0]
        count = len(self.selected_item_ids)

        if count > 1:
            self.menu.entryconfig(0, label=f"▶ Start / Resume Selected ({count} parts)")
            self.menu.entryconfig(1, label=f"⏸ Pause Selected ({count} parts)")
            self.menu.entryconfig(2, state="disabled")
            self.menu.entryconfig(3, label=f"🔁 Restart Selected from 0% ({count} parts)")
            self.menu.entryconfig(5, label=f"📋 Copy Links ({count} links)")
            self.menu.entryconfig(6, state="disabled")
            self.menu.entryconfig(8, label=f"🗑️ Remove Selected ({count} parts)")
            self.menu.entryconfig(9, label=f"❌ Delete Files & Remove ({count} parts)")
        else:
            self.menu.entryconfig(0, label="▶ Start / Resume This Part")
            self.menu.entryconfig(1, label="⏸ Pause This Part")
            self.menu.entryconfig(2, state="normal")
            self.menu.entryconfig(3, label="🔁 Restart from 0%")
            self.menu.entryconfig(5, label="📋 Copy Link")
            self.menu.entryconfig(6, state="normal")
            self.menu.entryconfig(8, label="🗑️ Remove from Queue")
            self.menu.entryconfig(9, label="❌ Delete File & Remove")

        self.menu.post(event.x_root, event.y_root)

    def _action_start_single(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            for item_id in items:
                self.manager.start_single_item(item_id, self._on_item_update)
            self.status_bar.config(text=f"Started/Resumed {len(items)} selected part(s).")

    def _action_pause_single(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            for item_id in items:
                self.manager.pause_single_item(item_id, self._on_item_update)
            self.status_bar.config(text=f"Paused {len(items)} selected part(s).")

    def _action_refresh_link(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            target_id = items[0]
            item = self.manager.get_item(target_id)
            if item:
                new_url = simpledialog.askstring(
                    "Refresh Expired Link",
                    f"Paste the new fresh direct link for:\n{item.filename}\n\n(It will resume from {format_size(item.downloaded_size)} without restarting from 0%!)",
                    parent=self.root
                )
                if new_url and new_url.strip().startswith("http"):
                    self.manager.update_item_url(target_id, new_url.strip(), self._on_item_update)
                    self.status_bar.config(text=f"Updated link for {item.filename}. Resuming...")

    def _action_restart_single(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            msg = f"Are you sure you want to delete progress and restart {len(items)} selected part(s) from 0%?" if len(items) > 1 else "Are you sure you want to delete progress and restart this part from 0%?"
            if messagebox.askyesno("Restart Download", msg):
                for item_id in items:
                    self.manager.restart_single_item(item_id, self._on_item_update)
                self.status_bar.config(text=f"Restarted {len(items)} part(s) from 0%")

    def _action_copy_link(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            urls = []
            for item_id in items:
                it = self.manager.get_item(item_id)
                if it:
                    urls.append(it.url)
            if urls:
                self.root.clipboard_clear()
                self.root.clipboard_append("\n".join(urls))
                self.status_bar.config(text=f"Copied {len(urls)} link(s) to clipboard.")

    def _action_show_in_folder(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            target_id = items[0]
            item = self.manager.get_item(target_id)
            if item and os.path.exists(item.filepath):
                if sys.platform == "darwin":
                    subprocess.Popen(["open", "-R", item.filepath])
                elif sys.platform == "win32":
                    subprocess.Popen(f'explorer /select,"{os.path.normpath(item.filepath)}"')
                else:
                    self._open_dest_folder()
            else:
                self._open_dest_folder()

    def _action_remove_from_queue(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            for item_id in items:
                iid_str = str(item_id)
                self.manager.remove_item(item_id, delete_disk_file=False)
                if self.tree.exists(iid_str):
                    self.tree.delete(iid_str)
            self.status_bar.config(text=f"Removed {len(items)} part(s) from queue.")
            self.selected_item_ids = []
            self.selected_item_id = None

    def _action_delete_file_and_remove(self):
        items = getattr(self, "selected_item_ids", []) or ([self.selected_item_id] if self.selected_item_id else [])
        if items:
            msg = f"Are you sure you want to permanently delete downloaded files on disk and remove {len(items)} selected part(s) from the queue?" if len(items) > 1 else f"Are you sure you want to permanently delete file on disk and remove part #{items[0]} from queue?"
            if messagebox.askyesno("Delete File", msg):
                for item_id in items:
                    iid_str = str(item_id)
                    self.manager.remove_item(item_id, delete_disk_file=True)
                    if self.tree.exists(iid_str):
                        self.tree.delete(iid_str)
                self.status_bar.config(text=f"Deleted files and removed {len(items)} part(s).")
                self.selected_item_ids = []
                self.selected_item_id = None

    def _clean_queue(self):
        self.manager.clear_completed_or_invalid()
        for row in self.tree.get_children():
            self.tree.delete(row)
        self._load_saved_session()
        self.status_bar.config(text="Cleaned completed and invalid webpage links from queue.")

    def _open_dest_folder(self):
        folder = self.dest_dir_var.get()
        if os.path.exists(folder):
            if sys.platform == "darwin":
                subprocess.Popen(["open", folder])
            elif sys.platform == "win32":
                os.startfile(folder)
            else:
                subprocess.Popen(["xdg-open", folder])

    def _browse_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.dest_dir_var.get())
        if chosen:
            self.dest_dir_var.set(chosen)

    def _update_concurrency(self):
        try:
            val = self.concurrent_var.get()
            self.manager.max_concurrent = max(1, min(val, 5))
        except Exception:
            pass

    def _open_check_links_window(self):
        raw_text = self.txt_links.get("1.0", tk.END).strip()
        if not raw_text:
            messagebox.showinfo("No Links", "Please paste your download links into the box first!")
            return

        urls = []
        seen = set()
        for line in raw_text.splitlines():
            u = line.strip()
            if (u.startswith("http://") or u.startswith("https://")) and u not in seen:
                seen.add(u)
                urls.append(u)

        if not urls:
            messagebox.showinfo("No Valid Links", "No valid http/https links found in the box.")
            return

        win = tk.Toplevel(self.root)
        win.title(f"🔍 Check & Select Parts ({len(urls)} links)")
        win.geometry("860x560")
        win.minsize(720, 420)
        win.configure(bg=self.bg_dark)
        win.transient(self.root)

        top_frame = tk.Frame(win, bg=self.bg_card, padx=12, pady=10)
        top_frame.pack(fill=tk.X, padx=12, pady=(12, 8))

        status_lbl = tk.Label(
            top_frame,
            text=f"⏳ Checking 0 / {len(urls)} links...",
            font=("Helvetica", 10, "bold"),
            bg=self.bg_card,
            fg=self.accent_yellow
        )
        status_lbl.pack(side=tk.LEFT)

        btn_tools = tk.Frame(top_frame, bg=self.bg_card)
        btn_tools.pack(side=tk.RIGHT)

        table_frame = tk.Frame(win, bg=self.bg_card, padx=10, pady=10)
        table_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 8))

        columns = ("check", "id", "filename", "size", "status")
        check_tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            style="Custom.Treeview"
        )
        check_tree.heading("check", text="Pick")
        check_tree.heading("id", text="#")
        check_tree.heading("filename", text="File Name")
        check_tree.heading("size", text="Size")
        check_tree.heading("status", text="Status")

        check_tree.column("check", width=55, anchor=tk.CENTER)
        check_tree.column("id", width=40, anchor=tk.CENTER)
        check_tree.column("filename", width=440, anchor=tk.W)
        check_tree.column("size", width=110, anchor=tk.CENTER)
        check_tree.column("status", width=150, anchor=tk.CENTER)

        check_tree.tag_configure("ready", foreground="#cdd6f4")
        check_tree.tag_configure("dead", foreground="#f38ba8")
        check_tree.tag_configure("unchecked", foreground="#6c7086")
        check_tree.tag_configure("checking", foreground="#f9e2af")

        sb = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=check_tree.yview)
        check_tree.configure(yscrollcommand=sb.set)
        check_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        # Store per-row state: iid -> {"url": ..., "filename": ..., "size": ..., "checked": bool, "ok": bool, "status": ...}
        row_data = {}
        for idx, u in enumerate(urls, start=1):
            iid = str(idx)
            guess_name = _extract_filename_from_headers_or_url(None, u, idx)
            row_data[iid] = {
                "url": u,
                "filename": guess_name,
                "size": 0,
                "checked": False,
                "ok": False,
                "status": "⏳ Checking..."
            }
            check_tree.insert(
                "",
                tk.END,
                iid=iid,
                values=("☐", idx, guess_name, "-", "⏳ Checking..."),
                tags=("checking",)
            )

        bottom_frame = tk.Frame(win, bg=self.bg_dark, padx=12, pady=10)
        bottom_frame.pack(fill=tk.X)

        dl_btn = tk.Button(
            bottom_frame,
            text="⬇ Download Selected (0)",
            font=("Helvetica", 11, "bold"),
            bg=self.accent_green,
            fg="#11111b",
            padx=18,
            pady=7,
            relief=tk.FLAT
        )
        dl_btn.pack(side=tk.RIGHT, padx=(8, 0))

        cancel_btn = tk.Button(
            bottom_frame,
            text="✖ Cancel",
            font=("Helvetica", 10, "bold"),
            bg="#313244",
            fg=self.fg_text,
            padx=14,
            pady=7,
            relief=tk.FLAT,
            command=win.destroy
        )
        cancel_btn.pack(side=tk.RIGHT)

        def refresh_download_count():
            cnt = sum(1 for d in row_data.values() if d["checked"])
            dl_btn.config(text=f"⬇ Download Selected ({cnt})")

        def update_row_visual(iid):
            if not win.winfo_exists() or not check_tree.exists(iid):
                return
            d = row_data[iid]
            mark = "☑" if d["checked"] else "☐"
            sz = format_size(d["size"]) if d["size"] > 0 else "-"
            tag = "ready" if (d["ok"] and d["checked"]) else ("unchecked" if d["ok"] else "dead")
            check_tree.item(iid, values=(mark, iid, d["filename"], sz, d["status"]), tags=(tag,))

        def on_tree_click(event):
            iid = check_tree.identify_row(event.y)
            if not iid or iid not in row_data:
                return
            d = row_data[iid]
            d["checked"] = not d["checked"]
            update_row_visual(iid)
            refresh_download_count()

        def on_space_key(event):
            for iid in check_tree.selection():
                if iid in row_data:
                    row_data[iid]["checked"] = not row_data[iid]["checked"]
                    update_row_visual(iid)
            refresh_download_count()

        check_tree.bind("<Button-1>", on_tree_click)
        check_tree.bind("<space>", on_space_key)

        def select_all():
            for iid, d in row_data.items():
                if d["ok"]:
                    d["checked"] = True
                    update_row_visual(iid)
            refresh_download_count()

        def deselect_all():
            for iid, d in row_data.items():
                d["checked"] = False
                update_row_visual(iid)
            refresh_download_count()

        def english_only():
            for iid, d in row_data.items():
                if not d["ok"]:
                    d["checked"] = False
                else:
                    fn = d["filename"].lower()
                    is_other_lang = ("fg-selective-" in fn and "english" not in fn) or ("fg-optional-" in fn)
                    d["checked"] = not is_other_lang
                update_row_visual(iid)
            refresh_download_count()

        tk.Button(
            btn_tools,
            text="☑ Select All",
            font=("Helvetica", 9, "bold"),
            bg="#313244",
            fg=self.accent_blue,
            padx=8,
            pady=4,
            relief=tk.FLAT,
            command=select_all
        ).pack(side=tk.LEFT, padx=3)

        tk.Button(
            btn_tools,
            text="☐ Deselect All",
            font=("Helvetica", 9),
            bg="#313244",
            fg=self.fg_sub,
            padx=8,
            pady=4,
            relief=tk.FLAT,
            command=deselect_all
        ).pack(side=tk.LEFT, padx=3)

        tk.Button(
            btn_tools,
            text="🇬🇧 English Only",
            font=("Helvetica", 9, "bold"),
            bg="#313244",
            fg=self.accent_green,
            padx=8,
            pady=4,
            relief=tk.FLAT,
            command=english_only
        ).pack(side=tk.LEFT, padx=3)

        def start_selected_downloads():
            selected = [d for d in row_data.values() if d["checked"]]
            if not selected:
                messagebox.showinfo("Nothing Selected", "Please tick at least one part to download!", parent=win)
                return

            dest_dir = self.dest_dir_var.get()
            selected_urls = set()
            for d in selected:
                url = d["url"]
                selected_urls.add(url)
                item = self.manager.add_url(url, dest_dir, filename=d["filename"], total_size=d["size"])
                item_id_str = str(item.item_id)
                sz_str = format_size(item.total_size) if item.total_size > 0 else "0 B"
                if not self.tree.exists(item_id_str):
                    self.tree.insert(
                        "",
                        tk.END,
                        iid=item_id_str,
                        values=(
                            item.item_id,
                            item.filename,
                            sz_str,
                            "0%",
                            "-",
                            "--:--",
                            item.status
                        ),
                        tags=("queued",)
                    )

            # Clear all checked/processed links from the input box
            current_box = self.txt_links.get("1.0", tk.END).strip()
            all_box_urls = set(row_data[i]["url"] for i in row_data)
            remaining = [
                line.strip() for line in current_box.splitlines()
                if line.strip() and line.strip() not in all_box_urls
            ]
            self.txt_links.delete("1.0", tk.END)
            if remaining:
                self.txt_links.insert(tk.END, "\n".join(remaining))

            win.destroy()
            self.status_bar.config(text=f"Queued {len(selected)} selected part(s). Downloading (Max {self.manager.max_concurrent} at a time)...")
            self.manager.resume_all(self._on_item_update)

        dl_btn.config(command=start_selected_downloads)

        # Run parallel metadata check in background
        def run_checks():
            done_count = 0
            ok_count = 0
            fail_count = 0

            def on_one_done(iid, res):
                nonlocal done_count, ok_count, fail_count
                if not win.winfo_exists():
                    return
                done_count += 1
                if res["ok"]:
                    ok_count += 1
                else:
                    fail_count += 1
                row_data[iid]["filename"] = res["filename"]
                row_data[iid]["size"] = res["size"]
                row_data[iid]["ok"] = res["ok"]
                row_data[iid]["checked"] = res["ok"]
                row_data[iid]["status"] = res["status"]
                update_row_visual(iid)
                refresh_download_count()
                if done_count < len(urls):
                    status_lbl.config(text=f"⏳ Checking {done_count} / {len(urls)} links...", fg=self.accent_yellow)
                else:
                    status_lbl.config(
                        text=f"✅ Checked {len(urls)} links: {ok_count} ready, {fail_count} failed/dead",
                        fg=self.accent_green if fail_count == 0 else self.accent_yellow
                    )

            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                future_to_iid = {
                    pool.submit(fetch_link_metadata, u, idx): str(idx)
                    for idx, u in enumerate(urls, start=1)
                }
                for fut in concurrent.futures.as_completed(future_to_iid):
                    if not win.winfo_exists():
                        break
                    iid = future_to_iid[fut]
                    try:
                        res = fut.result()
                    except Exception as e:
                        res = {
                            "index": int(iid),
                            "url": row_data[iid]["url"],
                            "filename": row_data[iid]["filename"],
                            "size": 0,
                            "status": f"❌ Error: {str(e)[:20]}",
                            "ok": False,
                        }
                    win.after(0, on_one_done, iid, res)

        threading.Thread(target=run_checks, daemon=True).start()

    def _start_downloading(self):
        raw_text = self.txt_links.get("1.0", tk.END).strip()
        if raw_text:
            dest_dir = self.dest_dir_var.get()
            remaining_lines = []
            added_count = 0
            skipped_webpages = 0

            for line in raw_text.splitlines():
                url = line.strip()
                if not url:
                    continue
                if url.startswith("http://") or url.startswith("https://"):
                    if is_direct_download_url(url):
                        item = self.manager.add_url(url, dest_dir)
                        item_id_str = str(item.item_id)
                        if not self.tree.exists(item_id_str):
                            self.tree.insert(
                                "",
                                tk.END,
                                iid=item_id_str,
                                values=(
                                    item.item_id,
                                    item.filename,
                                    "0 B",
                                    "0%",
                                    "-",
                                    "--:--",
                                    item.status
                                ),
                                tags=("queued",)
                            )
                            added_count += 1
                    else:
                        skipped_webpages += 1
                        remaining_lines.append(url)
                else:
                    remaining_lines.append(url)

            self.txt_links.delete("1.0", tk.END)
            if remaining_lines:
                self.txt_links.insert(tk.END, "\n".join(remaining_lines))

            if skipped_webpages > 0:
                messagebox.showwarning(
                    "Direct Links Required",
                    f"{skipped_webpages} link(s) appear to be webpage URLs rather than direct download links.\n\n"
                    "Please paste direct download links (or let the browser userscript send them)."
                )

        if not self.manager.items:
            messagebox.showinfo("Queue Empty", "No downloads in queue. Paste download links above and click 'Start / Resume All'!")
            return

        self.status_bar.config(text=f"Downloading in progress (Max {self.manager.max_concurrent} simultaneous downloads)...")
        self.manager.resume_all(self._on_item_update)

    def _retry_failed(self):
        self.status_bar.config(text="Retrying all failed files...")
        self.manager.retry_failed(self._on_item_update)

    def _pause_all(self):
        self.status_bar.config(text="Downloads paused.")
        self.manager.pause_all(self._on_item_update)

    def _on_item_update(self, item):
        self.root.after(0, self._sync_tree_item, item)

    def _sync_tree_item(self, item):
        item_id_str = str(item.item_id)
        if not self.tree.exists(item_id_str):
            return

        prog_pct = 0
        if item.total_size > 0:
            prog_pct = int((item.downloaded_size / item.total_size) * 100)

        size_str = (
            f"{format_size(item.downloaded_size)} / {format_size(item.total_size)}"
            if item.total_size > 0
            else format_size(item.downloaded_size)
        )
        speed_str = format_speed(item.speed) if item.speed > 0 else "-"
        eta_str = format_time(item.eta) if item.eta > 0 else "--:--"

        tag = "queued"
        if "File Not Found" in item.status or "404" in item.status:
            tag = "file_not_found"
        elif "Failed" in item.status:
            tag = "failed"
        elif item.status == "Completed":
            tag = "completed"
        elif item.status == "Downloading":
            tag = "downloading"
        elif item.status == "Paused":
            tag = "paused"

        self.tree.item(
            item_id_str,
            values=(
                item.item_id,
                item.filename,
                size_str,
                f"{prog_pct}%",
                speed_str,
                eta_str,
                item.status
            ),
            tags=(tag,)
        )

    def _start_clipboard_watcher(self):
        def watcher():
            try:
                if self.clipboard_watch_active.get():
                    clip = self.root.clipboard_get().strip()
                    if clip and clip != self.last_clipboard_val:
                        self.last_clipboard_val = clip
                        if clip.startswith("http://") or clip.startswith("https://"):
                            if is_direct_download_url(clip):
                                if any(x in clip.lower() for x in [".rar", "/d/", "download", "fitgirl", "proxy", "tunnel"]):
                                    dest_dir = self.dest_dir_var.get()
                                    item = self.manager.add_url(clip, dest_dir)
                                    item_id_str = str(item.item_id)
                                    if not self.tree.exists(item_id_str):
                                        self.tree.insert(
                                            "",
                                            tk.END,
                                            iid=item_id_str,
                                            values=(
                                                item.item_id,
                                                item.filename,
                                                "0 B",
                                                "0%",
                                                "-",
                                                "--:--",
                                                item.status
                                            )
                                        )
                                        self.status_bar.config(
                                            text=f"📋 Direct link received: {item.filename[:45]}"
                                        )
                                        self.manager.start_next_downloads(self._on_item_update)
            except Exception:
                pass
            self.root.after(1000, watcher)

        self.root.after(1000, watcher)


def main():
    root = tk.Tk()
    app = FitGirlDownloaderGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()

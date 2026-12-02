# ⚡ FitGirl Multi-Part Downloader (FuckingFast & DataNodes)

A high-speed Multi-Part Download Manager built specifically for downloading split FitGirl Repacks game archives (`.part01.rar`, `.part02.rar`, etc.). Directly supports **FuckingFast (REALLY Fucking Fast)** and **DataNodes**.

---

## 🌟 Key Features

1. **Full FuckingFast (REALLY Fucking Fast) Support:**
   - Download at maximum speed with no ads or countdowns.
   - Send all links to the downloader with a single click from the FitGirl page.
2. **Multi-Day Resume (Pause Across Reboots & Shutdowns):**
   - No need to leave your PC running continuously when downloading large 50GB–100GB games. Shut down your PC at night and turn it back on the next day—downloads resume right where you left off (progress never resets to 0%).
3. **1-by-1 Sequential Auto-Grab:**
   - Opens tabs one by one with active focus in the browser, grabs the direct link into the app, auto-closes the tab, and opens the next link—completely avoiding Cloudflare failures.
4. **No Python Needed on Windows:**
   - Runs as a standalone `.exe`, so Windows users don't need to install extra software or Python.
5. **"Refresh Expired Link" Feature:**
   - Even if direct links expire after 24 hours, you don't lose the GBs already downloaded—just right-click and provide a fresh link to continue from where it stopped.

---

## 🚀 How to Use

### Step 1: Run the Tool
* **Windows Users:**
  - Double-click `FitGirlDownloader.exe` to open it (no Python required).
* **Mac Users:**
  - Run in Terminal:
    ```bash
    python3 downloader.py
    ```

### Step 2: Install the Tampermonkey Userscript in Your Browser
1. Install [Tampermonkey](https://chromewebstore.google.com/detail/tampermonkey/dhdgffkkebhmkfjojejmpbldmpobfkfo) on **Chrome / Brave / Edge**.
2. Install this script into Tampermonkey:
   👉 **[`datanodes_autoclicker.user.js`](https://raw.githubusercontent.com/Gimhana2004/Fitgirl-Downloder/main/datanodes_autoclicker.user.js)**

### Step 3: Download!
1. Paste the links under **Filehoster: FuckingFast** from the FitGirl Repack page into the top box of the tool (or click the green button that appears at the bottom of the FitGirl page).
2. Click **`🌐 Start 1-by-1 Auto-Grab`**.
3. The browser will automatically pass the direct links to the tool and start downloading at full speed!

---

## 📦 How to Build the Windows Standalone EXE
On a Windows PC: double-click `build_windows_exe.bat`. This will generate `dist\FitGirlDownloader.exe`.

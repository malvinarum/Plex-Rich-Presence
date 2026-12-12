# PlexRPC - Advanced Discord Rich Presence for Plex

<img src="https://raw.githubusercontent.com/malvinarum/Plex-Rich-Presence/refs/heads/main/assets/icon.png" width="300"> 

![Version](https://img.shields.io/badge/version-v2.6-blue?style=for-the-badge&color=e5a00d)
![Downloads](https://img.shields.io/github/downloads/malvinarum/Plex-Rich-Presence/total?style=for-the-badge&color=2d2d2d)
![Platform](https://img.shields.io/badge/platform-Windows-blue?style=for-the-badge)

<a href="https://github.com/sponsors/malvinarum">
  <img src="https://img.shields.io/badge/Sponsor-GitHub-ea4aaa?style=for-the-badge&logo=github&logoColor=white" alt="Sponsor on GitHub" />
</a>
<a href="https://www.buymeacoffee.com/malvinarum">
  <img src="https://img.shields.io/badge/Buy_Me_A_Coffee-Donate-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black" alt="Buy Me A Coffee" />
</a>

---

**PlexRPC** is a modern, lightweight, and user-friendly application that syncs your Plex media status to your Discord profile. 

Unlike other scripts that require editing complex JSON config files, PlexRPC features a **Unified Setup Wizard** that handles everything for you—from secure login to custom library settings.
No installation or Python required. Download PlexRPC.exe, double-click it, sign in with your Plex account in the browser, and you’re done. It runs quietly in your system tray.

## ✨ New in v2.6

> ⚠️ **Updating from v2.5 or older?** Quit the old version first (right-click the tray icon → **Quit**), then download and run the new `PlexRPC.exe`. This is the last update you have to install by hand: from 2.6 on, PlexRPC updates itself.

* **🔄 Automatic Updates:** PlexRPC checks for new versions at startup and every few hours. A small card near the tray offers **Update now**, **Later** or **Skip this version**, shows the download progress, and restarts the app when it's done. Nothing installs without your click, and every download is checked against the release's SHA256 before it replaces anything.
* **🎮 Discord Phoenix Support:** Your status shows up again on Discord's new desktop app (Phoenix). (#12)
* **☁️ New Backend:** PlexRPC now uses the new [PlexRPC API](https://github.com/malvinarum/PlexRPC-API). Artwork is cached at the edge, so it shows up faster, and the stray "Update Required" status some 2.5 users saw is gone for good. (#11) The API's code is public, and [its health page](https://plexrpc-api.malvinarum.com/v2/health) shows exactly which commit is running.
* **🔐 Verified Builds:** From now on, every release is built by GitHub Actions straight from this repository and comes with a build attestation, so you can check that your download is exactly that build (see [Verify your download](#-verify-your-download)).
* **🛡️ Fewer Antivirus False Positives:** The exe is no longer UPX-compressed, which antivirus tools often mistake for malware.

## 🔙 From v2.5

* **🏷️ Title in Discord Status:** Your Discord status shows what you're playing instead of the app name: "Watching Unthinkable" or "Listening to Disturbed" instead of "Watching Plex". You can switch back anytime with the **Show Title in Status** option in the tray menu.
* **🎵 Cleaner Music Line:** The artist line shows just the artist name (e.g. "Disturbed" instead of "by Disturbed"), so it reads naturally in the short status.
* **🐞 Login Error Fix:** If signing in fails, the error message now actually appears instead of being silently swallowed.

## ✨ Key Features

### 🎬 In your Discord status

* **🏷️ What You're Playing:** "Watching Unthinkable" or "Listening to Disturbed" instead of just "Watching Plex". Prefer the classic look? Untick **Show Title in Status** in the tray menu.
* **🖼️ Real Artwork & Links:** Posters from **TMDB** for movies and shows (matched by title *and* year, so remakes get the right poster), album art from **Deezer** for music, and covers from **Google Books** for audiobooks, each with a **View on TMDB / Deezer / Book** button.
* **🎵 Rich Music Details:** The artist on the second line, and the **album name** in the hover text and third line.
* **🎧 Audiobook Recognition:** Detects audiobook libraries and shows book covers and authors instead of generic placeholders.
* **📊 Progress Bar & Pause Detection:** A live progress bar for videos, tracks and audiobooks. Pausing switches the status to "(Paused)" and hides the bar so the timer doesn't drift.

### 🖥️ In the app

* **🧙‍♂️ Configless Setup:** A guided wizard links your account, picks your server and your user profile. No config files to edit.
* **⚡ Instant Connect:** Remembers the server address that worked last time and connects in about a second.
* **👥 Plex Home & Managed Users:** You choose exactly which profile to track, which is great for shared family servers. Matching works even if your display name differs from your username.
* **👻 Privacy Mode:** Pause your Rich Presence from the tray without closing the app.
* **🟢 Status at a Glance:** The tray icon's color shows what's happening:
  * 🟢 **Green:** Playing
  * 🔵 **Blue:** Paused
  * ⚪ **Grey:** Privacy Mode (Paused Presence)
  * 🟠 **Orange:** Idle (No active session)
  * 🟡 **Yellow:** Connecting to Discord
  * 🔴 **Red:** Connection Error
* **🔄 Automatic Updates:** New versions are offered right from the app, then downloaded, verified and installed with one click. **Check for Updates** in the tray menu checks on demand.
* **🚀 Run on Startup:** Set and forget: toggle **Run on Startup** in the tray menu.

### 🔒 Under the hood

* **🔐 Encrypted Login:** Your Plex token is protected with Windows DPAPI, so only your Windows user on your PC can read it.
* **☁️ Open-Source Backend:** Artwork comes through the [PlexRPC API](https://github.com/malvinarum/PlexRPC-API), which keeps the TMDB and Google Books keys off your PC. Its code is public, and [its health page](https://plexrpc-api.malvinarum.com/v2/health) shows which commit is running.
* **📶 Graceful When Things Go Wrong:** Lookups are cached, failed ones aren't retried every few seconds, and the app backs off and reconnects on its own if Plex, Discord or the metadata service is unavailable.
* **🔂 One Copy at a Time:** A second PlexRPC can't start and fight over your Discord status.
* **🧹 Tidy by Default:** Runs silently in the tray, keeps its log file small, and **Reset Config** in the tray menu wipes your settings cleanly.

## 📥 Installation

1.  Download the latest **`PlexRPC.exe`** from the [Releases Page](https://github.com/malvinarum/Plex-Rich-Presence/releases).
2.  Double-click to run.
3.  Follow the **Setup Wizard**:
    * **Login:** A browser window will open. Click "Approve" to link your account securely.
    * **Server:** Choose which Plex Media Server to track. Connecting can take up to a minute the first time.
    * **User:** Select your specific user profile.
    * **Libraries:** (Optional) Check any libraries that contain Audiobooks for enhanced metadata.
4.  **Done!** The app will minimize to your system tray. 
5.  *(Optional)* Right-click the tray icon and check **"Run on Startup"** to have it launch automatically with Windows.

PlexRPC keeps itself up to date from here on: when a new version is out, a small card near the tray offers to install it.

> ℹ️ Because PlexRPC isn't code-signed, Windows SmartScreen may show "Windows protected your PC" the first time. Click **More info → Run anyway**. Windows may also scan the new `.exe` for a few seconds on first launch.

### 🔐 Verify your download

From v2.6 on, every release is built by GitHub Actions from this repository's code, never on someone's PC. Each release lists the file's **SHA256**, a link to the build log, and its **VirusTotal** result. To check that your file really is that build, install the [GitHub CLI](https://cli.github.com/) and run:

```
gh attestation verify PlexRPC.exe -R malvinarum/Plex-Rich-Presence
```

It confirms which commit and workflow built the file; a modified file fails the check.

## App Screenshots
<img width="502" height="582" alt="image" src="https://github.com/user-attachments/assets/e0836bc7-03d5-4d0e-b181-086ab2312d5a" />
<img width="502" height="582" alt="image" src="https://github.com/user-attachments/assets/04ededdd-e8f0-43b5-b3a2-d040c6a3aea3" />
<img width="502" height="582" alt="image" src="https://github.com/user-attachments/assets/fa99768e-8904-41f2-92b4-6384a8d8bc2c" />
<img width="502" height="582" alt="image" src="https://github.com/user-attachments/assets/bda61806-d74a-4f27-aab7-f4fe06638672" />

## Rich Presence Screenshots
**TV Series**\
<img width="315" height="207" alt="image" src="https://github.com/user-attachments/assets/73ec1730-3e4c-4166-b4b1-1ad497e4b9ac" />\
**Movies**\
<img width="315" height="207" alt="image" src="https://github.com/user-attachments/assets/b15c1efa-8a65-486f-bb4f-300c7b142585" />\
**Music**\
<img width="315" height="207" alt="image" src="https://github.com/user-attachments/assets/09150d49-e6c6-4a25-bfe5-8b39e6283c2c" />\
**Audiobook**\
<img width="315" height="207" alt="image" src="https://github.com/user-attachments/assets/29122f9c-fd88-41ff-8a4e-9c435d1c2994" />


## 🛠️ Troubleshooting

**"I want to reset my settings"**
* **Option 1 (Easiest):** Right-click the PlexRPC icon in your System Tray and select **Reset Config**.
* **Option 2 (Manual):** Delete the file: `C:\Users\%USERNAME%\AppData\Roaming\PlexRPC\config.json`

**"It says Idle when I'm playing something"**
* This usually means you selected the wrong **User Profile** during setup.
* If your server has "Admin" and "Kids", make sure you select the one you actually watch on.
* Check `%APPDATA%\PlexRPC\app.log` for a line starting with `Active sessions found but none matched`. It lists the users Plex reported for each playing session, which is handy to include in a bug report.

**"The update didn't finish"**
* The update card says why. Nothing was changed; you're still on your current version. Use **Download page** to get the new version by hand, or try again later from **Check for Updates** in the tray menu.
* If your antivirus quarantined the downloaded update, see the next point.

**"My antivirus flags PlexRPC.exe"**
* PlexRPC is a Python app packaged with PyInstaller, which some antivirus tools flag on heuristics alone. Each release lists its VirusTotal result, and you can check the file with `gh attestation verify` (see [Verify your download](#-verify-your-download)).
* If your antivirus blocks it, please report it as a false positive to your antivirus vendor and [open an issue](https://github.com/malvinarum/Plex-Rich-Presence/issues).

**"It says PlexRPC is already running"**
* Another copy is already in your System Tray (check the hidden icons area). Quit it first if you want to restart the app.

**"Show Title in Status" is greyed out**
* This only happens when running from source with an old `pypresence`. Run `pip install -U pypresence` (4.6 or newer). The `.exe` release already includes it.

**"It says Plex Error after downgrading to v2.3"**
* v2.4 and later store your login in an encrypted format that older versions can't read. Use **Reset Config** and sign in again.

## 🧑‍💻 Development

If you want to run from source or build it yourself:

1.  **Clone the repo:**
    ```bash
    git clone https://github.com/malvinarum/Plex-Rich-Presence.git
    cd Plex-Rich-Presence
    ```

2.  **Install dependencies** (hash-locked; the build tools are in `requirements-build.txt`):
    ```bash
    pip install -r requirements-build.txt
    ```

3.  **Set up a backend:** the source only has a placeholder API address. Deploy your own [PlexRPC API](https://github.com/malvinarum/PlexRPC-API) (one click with its *Deploy to Cloudflare* button) and point the app at it:
    ```bash
    set PLEXRPC_API_URL=https://your-worker.your-account.workers.dev
    ```
    (PowerShell: `$env:PLEXRPC_API_URL = "https://..."`)

4.  **Run locally and run the tests:**
    ```bash
    python main.py
    python -m pytest
    ```

5.  **Build .exe (PyInstaller):**
    If you want to build the standalone executable, use the provided spec file:
    ```bash
    pyinstaller --clean PlexRPC.spec
    ```
    Official releases are built by the [Release build](.github/workflows/release.yml) workflow when a version tag is pushed. It runs the tests, builds with the same spec file, attests the exe and creates a draft release.

## 💛 Supporters

PlexRPC is a free, open-source side project. These people chose to support its development, and it genuinely keeps the project going. Thank you!

* **Jorrex**

Want to support PlexRPC too? [Buy me a coffee](https://www.buymeacoffee.com/malvinarum) or [sponsor on GitHub](https://github.com/sponsors/malvinarum).


## 📜 License

This project is licensed under the [GPL-3.0 license](LICENSE). Feel free to fork, modify, and distribute it, as long as derivative works are also released as open source under GPL-3.0.

## Disclaimer

**PlexRPC** is a community-developed, open-source project. It is **not** affiliated, associated, authorized, endorsed by, or in any way officially connected with **Plex, Inc.**, **Discord Inc.**, or any of their subsidiaries or affiliates.

* The official Plex website can be found at [https://www.plex.tv](https://www.plex.tv).
* The official Discord website can be found at [https://discord.com](https://discord.com).

The names "Plex", "Discord", as well as related names, marks, emblems, and images are registered trademarks of their respective owners. This application is intended for personal, non-commercial use only.

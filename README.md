<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src/assets/icon.png">
    <source media="(prefers-color-scheme: light)" srcset="src/assets/icon.png">
    <img src="src/assets/icon.png" alt="DDGS" width="160" />
  </picture>
</p>

<h1 align="center">Search everything. Download anything.</h1>

<p align="center">
  Automated private search across DuckDuckGo, Yahoo, Startpage, Wikipedia and more:<br>
  download videos &amp; images, scrape any page as Markdown, HTML or text, and let the Assistant do the work.
</p>

<p align="center">
  <a href="https://play.google.com/store/apps/details?id=ng.kiri.ddgs"><img src="https://img.shields.io/badge/Google_Play-3DDC84?style=for-the-badge&logo=google-play&logoColor=white" alt="Google Play Store" /></a>
  <a href="#download"><img src="https://img.shields.io/badge/Download_Windows_EXE-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows EXE" /></a>
  <a href="#download"><img src="https://img.shields.io/badge/Download_Linux_DEB-FCC624?style=for-the-badge&logo=linux&logoColor=black" alt="Linux DEB" /></a>
  <img src="https://img.shields.io/badge/Built_with-Flet_1.2.3-00B0FF?style=for-the-badge&logo=flutter&logoColor=white" alt="Flet 1.2.3" />
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.14" />
</p>

---

## Core Capabilities

| Capability | What it does |
| :--- | :--- |
| **Video downloads** | Per-video quality picker, live progress, cancel-safe. YouTube video and audio streams are fetched and merged in-app at every quality the video offers, from 144p up to 4K60/HDR when available (GitHub edition) |
| **Image downloads** | One tap from any image result, filenames cleaned automatically |
| **Any-format scraping** | Extract a page as Markdown, HTML, rich text, plain text or raw source and save it to a file |
| **Live source routing** | Web: DuckDuckGo, Yahoo, Startpage, Wikipedia, Grokipedia. Images/news: Bing, DuckDuckGo, Yahoo. Books: OpenLibrary. Video search falls back to YouTube when the DDG engine is unavailable. Providers come from the live `ddgs` registry, so disabled upstream sources disappear automatically |
| **Pro filters** | Video resolution/duration, 12 regions, safe search, time filters, up to 100 results |
| **The Assistant** | An agent that searches, fetches, saves and schedules for you, with an approve gate before anything is written |
| **Credits** | 50/day free, 500/day with Premium; a receipt on every answer; low balance never blocks work mid-turn |
| **Local-first** | History, settings and logs stay on your device. No account, no sign-up |

---

## Download

### Which version do I need?

| Feature | Google Play Store | GitHub (APK / Windows / Linux) |
| :--- | :---: | :---: |
| Private multi-source search (web, images, videos, news, books) | ✅ | ✅ |
| Scrape any page → Markdown / HTML / rich text / plain text / raw source | ✅ | ✅ |
| Download images to your device | ✅ | ✅ |
| Video downloads with quality picker | ✅ (non-YouTube sources) | ✅ |
| **YouTube video downloads** | ❌ disabled to comply with Play policy | ✅ every quality the video offers |
| Desktop builds (Windows / Linux) + in-app updates from GitHub | N/A (Android only) | ✅ |
| **DDGS Premium**: ad-free + 500 AI credits/day | ❌ not sold (free with ads) | ✅ in-app checkout: card, bank transfer, USDC |

> **Most users who can should use the GitHub build**: it is the full, unrestricted experience, signed with the same key. The Play edition exists for users who can only install from the store and carries the restrictions Google Play requires.

| Platform | Download | Notes |
| :---: | :---: | :--- |
| 🤖 **Android (full)** | [![Android APK](https://img.shields.io/badge/GitHub_APK-414141?style=flat-square&logo=github&logoColor=white)](#android-builds-github-edition) | **Full version**: all sources, including YouTube downloads |
| 🤖 **Android (Play)** | [![Play Store](https://img.shields.io/badge/Google_Play-414141?style=flat-square&logo=google-play&logoColor=white)](https://play.google.com/store/apps/details?id=ng.kiri.ddgs) | Policy edition: YouTube downloads disabled |
| 🪟 **Windows** | [![Windows Release](https://img.shields.io/badge/Download_Windows_Release-0078D6?style=flat-square&logo=windows&logoColor=white)](https://github.com/Nwokike/DDGS/releases/latest/download/DDGS.exe) | Standalone setup installer with desktop shortcut |
| 🐧 **Linux (Debian/Ubuntu)** | [![Linux DEB](https://img.shields.io/badge/Download_Linux_DEB-FCC624?style=flat-square&logo=linux&logoColor=black)](https://github.com/Nwokike/DDGS/releases/latest/download/DDGS.deb) | Ubuntu, Debian, Linux Mint, Pop!_OS |
| 🎩 **Linux (Fedora/RHEL)** | [![Linux RPM](https://img.shields.io/badge/Download_Linux_RPM-E91E63?style=flat-square&logo=redhat&logoColor=white)](https://github.com/Nwokike/DDGS/releases/latest/download/DDGS.rpm) | Fedora, openSUSE, RHEL, CentOS |
| 📦 **Linux (Universal)** | [![Linux TAR.GZ](https://img.shields.io/badge/Download_Linux_TAR.GZ-9C27B0?style=flat-square&logo=linux&logoColor=white)](https://github.com/Nwokike/DDGS/releases/latest/download/DDGS.tar.gz) | Portable archive for any distro |

Windows builds are packaged with Inno Setup following Flet's recommended flow. The portable binaries, setup and uninstaller are code-signed only when the `WINDOWS_CERTIFICATE_BASE64` and `WINDOWS_CERTIFICATE_PASSWORD` secrets are configured. Flet does not sign Windows builds and there is no built-in MSI; an unsigned setup triggers Microsoft Defender SmartScreen warnings until a trusted code-signing certificate is used.

#### Android builds (GitHub edition): per-architecture APKs

| Variant | Download | Notes |
| :--- | :---: | :--- |
| 📱 **ARM64** (most phones) | [**ddgs-arm64-v8a.apk**](https://github.com/Nwokike/DDGS/releases/latest/download/ddgs-arm64-v8a.apk) | Modern 64-bit Android, **full downloads** |
| 📱 **ARMv7** (older phones) | [**ddgs-armeabi-v7a.apk**](https://github.com/Nwokike/DDGS/releases/latest/download/ddgs-armeabi-v7a.apk) | Legacy 32-bit devices |
| 💻 **x86_64** (emulators) | [**ddgs-x86_64.apk**](https://github.com/Nwokike/DDGS/releases/latest/download/ddgs-x86_64.apk) | Chromebooks, Android emulators |

---

## Screenshots

### Desktop

<p align="center">
  <img src="screenshots/home_desktop.png" width="90%" alt="Home, dark mode" />
</p>
<p align="center"><em>Home in dark mode: search-first layout, category tabs, recent searches, capability cards</em></p>

<p align="center">
  <img src="screenshots/home_extract_desktop.png" width="90%" alt="Extract mode, light theme" />
</p>
<p align="center"><em>Extract mode in light theme: paste any URL and read it as Markdown, HTML or text</em></p>

### Mobile

<table>
  <tr>
    <td width="50%"><img src="screenshots/home_light_mobile.png" width="280" alt="Home" /></td>
    <td width="50%"><img src="screenshots/results_text_light_mobile.png" width="280" alt="Results with the Assistant overview" /></td>
  </tr>
  <tr>
    <td align="center"><em>Home with search tools and recents</em></td>
    <td align="center"><em>Results with the Assistant overview, sources and related searches (light)</em></td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%"><img src="screenshots/results_text_dark_mobile.png" width="280" alt="Results, dark mode" /></td>
    <td width="50%"><img src="screenshots/settings_premium_dark_mobile.png" width="280" alt="Premium in Settings" /></td>
  </tr>
  <tr>
    <td align="center"><em>Assistant overview in dark mode</em></td>
    <td align="center"><em>Premium active: 500 credits a day, ads removed</em></td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%"><img src="screenshots/assistant_scrape_light_mobile.png" width="280" alt="Scrape with approval" /></td>
    <td width="50%"><img src="screenshots/assistant_video_light_mobile.png" width="280" alt="Video download mission" /></td>
  </tr>
  <tr>
    <td align="center"><em>Assistant crawling a site, one approval before it writes</em></td>
    <td align="center"><em>Give it a mission: search, pick and download a video</em></td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%"><img src="screenshots/assistant_download_dark_mobile.png" width="280" alt="Downloaded file" /></td>
    <td width="50%"><img src="screenshots/assistant_models_light_mobile.png" width="280" alt="Model picker" /></td>
  </tr>
  <tr>
    <td align="center"><em>File saved straight to your device</em></td>
    <td align="center"><em>Live model catalog with rate hints</em></td>
  </tr>
</table>

<table>
  <tr>
    <td width="50%"><img src="screenshots/results_images_dark_mobile.png" width="280" alt="Image results" /></td>
    <td width="50%"><img src="screenshots/results_videos_dark_mobile.png" width="280" alt="Video results" /></td>
  </tr>
  <tr>
    <td align="center"><em>Image grid with one-tap save</em></td>
    <td align="center"><em>Video results with duration and views</em></td>
  </tr>
</table>

---

## The Assistant

Turn on **Assistant mode** in Settings and an **Ask Assistant** button appears on the search screen. It is an agent that **acts, not just explains**:

- **Searches and cites**: web, images, videos, news, books, with tappable citations and related searches.
- **Acts with approval**: save pages as Markdown/HTML/text, download video (YouTube included) or images, crawl a site, schedule recurring crawls. Each asks once before writing.
- **1 credit per model step** with a receipt on every answer. Overviews and summaries are free; manual search and downloads never use credits; a low balance never stops a turn mid-way.
- **Runs on your router**: every request goes to the in-app Kiri router (free models, your IP). The model picker shows the live catalog with rate hints; `auto` rotates across healthy models for you.

**DDGS Premium:** **$3.99/mo · $24.99/yr · $49.99 lifetime** (direct APK and desktop). Premium raises credits to **500/day** and removes ads on mobile.

---

## Privacy & Security

1. **No account, ever.** No sign-up, no login, no personal data collection.
2. **Searches go direct**: your device to the sources you chose. No server in the middle, no profiling by us.
3. **Everything stays on-device**: history, settings and logs, clearable from Settings.
4. **Transparent network calls**: update check once per launch, ads on the free build, and Assistant queries to your in-app router, with no training on your data.
5. **Configurable**: proxy support, SSL toggle, your choice of engines, region and safe search.

---

## Legal Disclaimer

DDGS is a metasearch and content-extraction tool for public search engines and publicly available pages. It does not store, cache or redistribute results. **Only download or save content you have the right to**: respect each site's terms and copyright (including YouTube's restrictions on downloading). Users are solely responsible for compliance with target sites' Terms of Service and local privacy regulations. The authors take no responsibility for misuse of this tool.

---

## Development

```bash
uv sync --frozen     # install exactly what uv.lock pins (includes dev tools)
uv run ruff check src tests
uv run pytest -q     # 412 tests
uv run flet run      # desktop app
```

**Version policy:** `pyproject.toml` is the single source of truth; CI fails
on any drift. `version.json` (the in-app update feed) tracks the published
app: CI prints a NOTICE while it lags a pending release and fails if it
ever runs ahead of the app.

| Layer | Technology |
| :--- | :--- |
| Frontend | Flet 1.2.3 (Flutter engine) |
| Search core | `ddgs` 9.16.3 active registry providers + OpenLibrary/YouTube fallbacks |
| HTTP | `primp` (Rust, HTTP/2 with browser emulation) |
| Assistant | kani agent loop over the in-app Kiri router |
| Media | primp downloads + mp4mux remux for YouTube streams |
| Storage | on-device JSON (settings, history, conversations) |

---

## Credits

- **Search core:** the [`ddgs`](https://github.com/deedy5/ddgs) library (MIT) by deedy5
- **HTTP client:** [`primp`](https://github.com/deedy5/primp) (Rust, HTTP/2)
- **MP4 remux:** [`mp4mux`](https://pypi.org/project/mp4mux/) (pure Python, MIT)
- **UI:** [Flet](https://flet.dev) (Flutter engine)

# BioType 🧠 — Cognitive Fatigue Detection via Keystroke Dynamics

BioType is a state-of-the-art Windows desktop application designed to monitor, analyze, and mitigate cognitive fatigue during daily work and gaming sessions. By running non-intrusively in the background, it captures keystroke dynamics and mouse inputs to compute real-time fatigue scores, adaptively learning the user's personal typing baseline and triggering smart, research-backed break interventions when fatigue levels cross critical thresholds.

---

## 🌟 Core Features

- **🎹 Non-Intrusive Keystroke Dynamics:** Capture fine-grained typing patterns—such as key dwell time (duration a key is held) and flight time (latency between keys)—without logging raw text, preserving user privacy.
- **🤖 Dual-Stage Machine Learning Engine:**
  - **Cold Start:** Employs universally-true heuristics (late-night typing, sharp error spikes, significant typing slowdowns) and an unsupervised **Isolation Forest** model for initial calibration (first 500 keys).
  - **Supervised Personalization:** Transitions to a supervised **Gradient Boosting / Random Forest** classifier once enough self-reports (labels) are collected, automatically correcting for user labeling bias.
- **🖥️ Context-Aware Scoring:** An intelligent **Context Engine** classifies typing into four categories (*PROSE*, *CODE*, *FOCUSED*, *RAPID*). It evaluates feature deviations from context-specific baselines, ensuring deliberate coding pauses aren't misclassified as fatigue.
- **🎮 Gaming Activity Classification:** Automatically detects active gaming sessions via win32 API foreground process inspection. It shifts from typing-focused analysis to gaming metrics (mouse speed variance, click timing consistency, key rhythm consistency, and KPM drop).
- **⏱️ Presence & Pause Management:**
  - Integrates OS-level idle tracking (`GetLastInputInfo`) alongside keystroke gap timers.
  - Automatically updates session states (*ACTIVE*, *MICRO_BREAK*, *BREAK*, *IDLE*).
  - Pauses scoring during breaks, resets sessions on prolonged inactivity (30+ mins), and applies intelligent exponential decay to fatigue scores during away periods.
- **🩺 Smart Experience Sampling:** Triggers self-report check-ins based on behavioral events (e.g., 45 minutes of continuous typing, sustained high fatigue score for 2+ minutes, or returning from a break) rather than annoying fixed intervals.
- **💡 3-Tier Multi-Modal Interventions:**
  - **Tier 1 (Mild Fatigue):** Dims screen brightness (via Windows WMI method calls) and sends quiet tray notifications.
  - **Tier 2 (Moderate Fatigue):** Suggests taking a short break with an interactive countdown timer card.
  - **Tier 3 (Severe Fatigue):** Triggers persistent warning indicators on screen and sounds an audio warning chime.
- **☁️ Cloud Authentication & Database Syncing:** Logs users in securely and syncs configuration options and telemetry variables to **Supabase**, with a local, multi-threaded **SQLite3** database handling offline storage and buffering.
- **🎨 Futuristic Cyber Dashboard:** A customized dark-theme customtkinter GUI featuring:
  - An animated radial dial (**ArcGauge**) that shifts colors (Green $\rightarrow$ Amber $\rightarrow$ Crimson) based on fatigue.
  - Custom canvas-rendered area chart sparklines showing historical fatigue trends.
  - Interactive profile management and configuration control settings.
- **🔌 Registry-based Windows Auto-Startup:** User-configurable startup launch registration (`HKEY_CURRENT_USER`), requiring no administrator privileges.

---

## 🏗️ Project Architecture & Layout

```
BioType_v8/
├── main.py                    # App entry point (Configures DPI and runs Auth/App)
├── requirements.txt           # Python dependency specifications
├── BUILD.bat                  # PyInstaller and Inno Setup automation script
├── START.bat                  # Automatic environment setup and launcher
├── biotype.spec               # PyInstaller compilation specification script
├── installer.iss              # Inno Setup installation compiler configurations
├── test_supabase.py           # Supabase connection diagnostic utility
├── app/                       # Main application source package
│   ├── core/
│   │   ├── biotype_app.py     # Central application orchestrator (Orchestrates engine hooks)
│   │   ├── auth_manager.py    # Supabase cloud authentication manager
│   │   ├── database.py        # Local SQLite database manager & async write worker thread
│   │   └── startup_manager.py # Windows registry run key configuration utilities
│   ├── monitors/
│   │   ├── keystroke_capture.py # Low-level global keyboard/mouse hooks (pynput)
│   │   ├── presence_monitor.py # GetLastInputInfo OS check & user presence status machine
│   │   ├── pause_manager.py   # Break duration tracker and decay rate processor
│   │   └── activity_detector.py # Process-based window classifier (WORK vs. GAMING detector)
│   ├── ai/
│   │   ├── ai_engine.py       # Scikit-learn fatigue prediction algorithms & baseline updater
│   │   ├── context_engine.py  # Typing classification engine (Prose/Code/Focused/Rapid)
│   │   └── label_collector.py # Smart experience check-in triggers & local labels manager
│   └── ui/
│       ├── gui.py             # Custom tkinter main HUD visual layout and custom Canvas components
│       ├── auth_ui.py         # Login, Registration, and password recovery panel UI
│       ├── intervention_engine.py # Monitors score updates and executes T1/T2/T3 actions
│       └── tray_notification.py # Pystray desktop tray icon controller & OS notifications
```

```mermaid
flowchart TD
    subgraph Capture Layer
        KB[Keystroke Capture] --> FE[Feature Extraction]
        MS[Mouse Capture] --> FE
        PM[Presence Monitor] --> |State: Active/Break/Idle| AM[BioTypeApp Orchestrator]
        AD[Activity Detector] --> |Classify: Work vs. Gaming| AM
    end

    subgraph AI Engine Layer
        FE --> CE[Context Engine]
        CE --> |Context: Prose/Code/Focused/Rapid| AI[Fatigue Engine]
        AI --> |Predicts Score| AM
        LC[Label Collector] --> |User Experience Labels| AI
    end

    subgraph Core & DB Layer
        AM --> |Async Logs| DB[(Local SQLite DB)]
        AM --> IE[Intervention Engine]
        DB -.-> |Data Backup & User Profile Sync| SB{Supabase Cloud API}
        AM_Auth[Auth Manager] <--> SB
    end

    subgraph Presentation Layer
        AM --> |Data Updates| GUI((customtkinter Main HUD))
        IE --> |Tier 1 Dimming| WMI[Windows WMI Brightness]
        IE --> |Tier 2 & 3 Overlays| GUI
        IE --> |Chimes| Sound[winsound API]
        Tray[System Tray Manager] <--> |Toggle Dashboard| GUI
    end
```

---

## 🛠️ Getting Started

### 📋 Prerequisites

* **Operating System:** Windows 10 or Windows 11 (required for Win32 API calls, Windows registry auto-run configuration, and WMI brightness adjustment).
* **Python version:** Python 3.10 or 3.11 is highly recommended.

### 🔌 Setup Cloud Backend (Supabase)

While BioType works out of the box in offline mode, connecting it to Supabase enables cross-device cloud authentication, profile synchronizations, and data backups:

1. Create a project at [supabase.com](https://supabase.com).
2. Grab your project API URL and public Anonymous Key from the API Settings tab.
3. Create a `.env` file in the root of the `BioType_v8` directory:
   ```env
   SUPABASE_URL=https://your-project-ref.supabase.co
   SUPABASE_KEY=your-anonymous-key-here
   ```

### 🚀 Running the App

1. **Automatic Script (Recommended):**
   Simply double-click the `START.bat` file in the project folder. This will automatically:
   * Verify your Python setup.
   * Verify and install all missing dependencies in `requirements.txt`.
   * Boot the login window followed by the main application dashboard.

2. **Manual Command Line Setup:**
   If you prefer setting up manually in your terminal:
   ```powershell
   # Install dependencies
   pip install -r requirements.txt
   
   # Run connection check (optional)
   python test_supabase.py
   
   # Start the application
   python main.py
   ```

---

## 📦 Compilation & Packaging

BioType is packaged with a compilation script that bundles the script files into a single Windows directory and compiles an installation wizard.

### 1. Build Requirements
* Install PyInstaller in your Python environment:
  ```powershell
  pip install pyinstaller
  ```
* Download and install **Inno Setup** (Version 6+) from [jrsoftware.org](https://jrsoftware.org/isinfo.php). Make sure the compiler command line tool (`ISCC.exe`) is added to the default installation path: `C:\Program Files (x86)\Inno Setup 6\ISCC.exe`.

### 2. Run the Build
Double-click `BUILD.bat` or run it from the Command Prompt. The script executes the following automated steps:
1. Cleans up existing `build/` and `dist/` folders.
2. Compiles `main.py` with the settings defined in `biotype.spec` into a standalone, compressed windowless directory structure inside `dist/BioType/`.
3. Invokes Inno Setup to compile `installer.iss`.
4. Outputs the setup wizard installer executable file to `installer_output/BioType_Setup_v1.0.0.exe`.

---

## 🔒 Privacy & Safety

BioType respects your privacy:
- **No Keystroke Logging:** The application **never** logs or stores the actual characters you type. Key names are processed purely inside memory triggers to detect backspace loops (editing speed metrics) or modifier ratios.
- **Local Computations:** Features are calculated as numerical aggregates (e.g. flight speed averages, variance ratios) and evaluated entirely on your local machine.
- **Telemetry Opt-Out:** Collected statistics and scores can be inspected and exported to CSV locally from the database settings pane.

---

## 📄 License & Attribution

This project is licensed under the MIT License. Feel free to fork, adapt, or build upon it!

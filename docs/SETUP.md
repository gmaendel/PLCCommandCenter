# Setting up PLC Command Center on your own Mac mini

PLC Command Center watches your PLCs (pumps, tanks, sensors…), keeps charts of the readings, and
alerts you when something goes wrong, by **iMessage** (a group chat), **push notifications** on your
phone or computer (free, no app or subscription), and/or **Telegram**. It runs quietly in the background
on a Mac mini, and you check on it from any phone or computer on your network.

> **Windows PC instead of a Mac?** Jump to **[section 11](#11-installing-on-windows)**. Everything works
> the same except iMessage (Apple only allows that on a Mac); use push notifications and/or Telegram.

This guide assumes no programming experience. Plan on about 30 minutes. Whenever it says
**Terminal**, open the *Terminal* app (Applications → Utilities → Terminal), paste the line shown,
and press Return.

> It only ever **reads** from your PLCs. It never writes values or changes anything in them.

---

## 1. What you need

- A **Mac mini** (any recent one; Apple silicon or Intel) running **macOS 13 Ventura or newer**,
  left on all the time and connected to the same network as your PLCs.
- An **Apple ID** signed in to the Messages app on that Mac (for iMessage alerts).
- Optional: a **Telegram** account (for Telegram alerts).

That's all. The installer downloads everything else (Apple's free Command Line Tools, Python
packages). Homebrew is **not** needed.

## 2. Run the one-line installer

Open **Terminal** on the Mac mini, paste this line, and press Return:

```
curl -fsSL https://raw.githubusercontent.com/gmaendel/PLCCommandCenter/main/install.sh | bash
```

It walks you through everything, step by step:

1. **Checks your Mac** (macOS version, Apple silicon or Intel).
2. **Installs Apple's Command Line Tools** if they're missing. A window pops up: click **Install**,
   accept the license and wait (5-20 minutes). The installer waits for it and carries on by itself.
3. **Downloads PLC Command Center** into `~/PLCCommandCenter` (press Return to accept, or type another folder).
4. **Asks you to choose a dashboard password**. Type it twice; nothing shows on screen while you type,
   and that's normal. You need this password to change settings on the dashboard.
5. **Installs the Python packages**, runs its self-tests (they never send real messages), creates an
   empty database and starts the two background services: the *poller*, which talks to the PLCs and
   sends alarms, and the *web* dashboard. Both start again by themselves whenever the Mac restarts.
6. **Offers to keep the Mac awake** and make it start again after a power cut (it asks for your Mac
   password for that).
7. **Full Disk Access.** It opens the right page in System Settings and shows *Python.app* in Finder, so
   you can drag it into the list (details in section 5c). When you press Return it checks that it worked.
8. **Opens Messages** so you can sign in and make the alarm group (section 5), then opens the dashboard.

At the end it prints a summary with the dashboard address, e.g. `http://192.168.1.50:8085`.

**Updating later:** run the same line again. It downloads the newest version and keeps your settings,
devices and history. **Removing it:** `~/PLCCommandCenter/install.sh --uninstall` (your files stay;
delete the folder to remove everything).

Also turn on **automatic login** (System Settings → Users & Groups → *Automatically log in as*), so that
after a power cut the Mac comes back by itself and the alarms start again.

<details><summary>Other ways to install (no internet one-liner, advanced options)</summary>

- **From a copy you were given** (git clone or an unzipped folder): open Terminal in that folder and run
  `./install.sh`. It installs from that folder.
- **Options:** `--dir FOLDER`, `--port 8090`, `--yes` (no questions; give the password with
  `--password-file FILE` or `PLCCC_DASHBOARD_PASSWORD=...`), `--no-power`, `--no-open`, `--dry-run`
  (show what it would do), `--label-prefix` (run a second copy side by side). `./install.sh --help` lists them.
  With curl: `curl -fsSL …/install.sh | bash -s -- --dir ~/PLC2 --port 8090`.
- **For whoever shares the project:** point friends at the GitHub page, or send a clean zip made with
  `git archive --format=zip -o ~/Desktop/PLCCommandCenter.zip HEAD`. That never includes your `.env`
  (passwords and tokens), your database, your devices, your dashboard layout, or your logs.
- The lower-level `scripts/install.sh` (used by the installer) still works on its own.

</details>

## 3. (Done by the installer)

The background services are named `com.plccommandcenter.poller` and `com.plccommandcenter.web`.
You don't need to touch them; the commands below use those names in case you ever need to restart one.

## 4. Open the dashboard

On the Mac, open Safari and go to **http://localhost:8085**.

From a phone or another computer on the same Wi-Fi, use the Mac's name or IP address, e.g.
**http://mac-mini.local:8085** or **http://192.168.1.50:8085**. You'll find both in
**System Settings → General → Sharing** (the "Local hostname") or **System Settings → Network → Details**.

To change anything, tap the **lock** icon (or Settings → **Unlock**) and enter your dashboard password.
It's remembered only until you close that browser tab.

### Changing the dashboard password later

```
open -e ~/PLCCommandCenter/.env
```

Change the line `DASHBOARD_PASSWORD='…'`, save, close TextEdit, then restart the dashboard:

```
launchctl kickstart -k gui/$(id -u)/com.plccommandcenter.web
```

## 5. iMessage alarms

### 5a. Messages must be signed in

Open the **Messages** app on the Mac mini and sign in with an Apple ID (**Messages → Settings →
iMessage**). It's best to use an Apple ID that is *not* one of the people receiving the alarms, so
you can tell the alarms apart. A spare Apple ID just for the Mac works well.

### 5b. Make the alarm group chat

1. In Messages (on the Mac or an iPhone signed in to the same Apple ID), start a **new group
   conversation** with everyone who should get alarms. A group needs at least two other people
   besides the Mac's Apple ID.
2. Send a first message, then **name the group**: in the conversation tap/click the group icon at the
   top, then **Change Name** (iPhone) or the **ⓘ** button → *Group name* (Mac).
   The default name the app uses is **`PLC Alarms`**.
3. Make sure the group shows up in **Messages on the Mac mini**.
4. On the dashboard: **Settings → iMessage alarm group**. If you used a different name, type exactly
   the same name and tap **Save**. Tap **Check**: it should say **✓ Group found in Messages**.
5. Tap **Send test message**. The first time, macOS asks **"Python" wants access to control
   "Messages"**: click **Allow**. The test message should appear in the group.

Missed that pop-up? Go to **System Settings → Privacy & Security → Automation → Python** and turn on
**Messages**.

### 5c. Full Disk Access (so replies can acknowledge an alarm)

When an alarm escalates, anyone can **reply in the group** (for example "ack" or "got it") to silence
further reminders. To see those replies the app needs to read the Messages history, and macOS only
allows that with **Full Disk Access**:

1. **System Settings → Privacy & Security → Full Disk Access**.
2. Click **+** (enter your Mac password), then press **⌘ Command + Shift + G** and paste this path:

   ```
   /Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9/Resources/Python.app
   ```

   Select **Python.app** and click **Open**, then make sure its switch is **on**.
   (The installer prints this exact path too. If your Python version is different, use the path it
   printed.)
3. Restart the poller so it picks up the permission:

   ```
   launchctl kickstart -k gui/$(id -u)/com.plccommandcenter.poller
   ```

You can also acknowledge an alarm with the **Acknowledge** button on the dashboard's Overview page.

## 6. Telegram alarms (optional, recommended)

Telegram is set up entirely on the dashboard. There are no files to edit.

1. In Telegram, open a chat with **@BotFather** (the official one, with the blue check mark), send
   **`/newbot`**, and answer its two questions (a display name, then a username ending in `bot`).
   BotFather replies with a **token** that looks like `123456789:AAH…`. Copy it, and keep it private.
2. On the dashboard: **Settings → Telegram alerts**. Unlock, paste the token into **Bot token**, and
   tap **Save token**.
3. In Telegram, make a **group** for alarms (or use one you already have), **add your new bot** to it,
   and **send any message** in the group (e.g. "hello"). To get alarms privately instead, open a chat
   with your bot and tap **Start**.
4. Back on the dashboard, tap **Find my chat**. Your group appears in the list. Tap **Add**. Add as
   many groups or people as you like; each one gets every alarm. Use **Remove** to stop one.
   - *"No messages yet"*: send another message in the group, wait a few seconds, and tap Find again.
   - *"webhook"*: this bot is already used by another program. Make a new bot just for this app.
   - Know the chat ID already? Type it in the box (e.g. `-1001234567890`) and tap **Add**.
5. Tap **Send test**. The test message should arrive within a few seconds.

The **switch** at the top of the card turns Telegram alarms on and off without losing the setup.
Changes take effect immediately; nothing needs restarting. Telegram only *sends* alarms. To
acknowledge an alarm, reply in the iMessage group or use the dashboard.

## 6b. Push notifications on your phone (free)

Push notifications come straight from the dashboard to your phone or computer, like an app's
notifications, with no app store, account or monthly fee. They work alongside iMessage and Telegram:
every alarm goes to every channel that is switched on in **Settings → Alert channels**.

**It needs an `https://` address.** Phones only allow push from secure sites, so open the dashboard
through your Cloudflare tunnel address (section 10), not `http://192.168.x.x:8085`.

**iPhone / iPad (iOS 16.4 or newer):**

1. Open the dashboard's `https://` address in **Safari**.
2. Tap **Share** (square with an arrow) → **Add to Home Screen** → **Add**.
3. Open **PLC Center** from the home screen (not from Safari).
4. Go to **Settings → Push notifications** and tap **Turn on alerts on this device**. Tap **Allow**
   when iOS asks, then enter the dashboard password.
5. Tap **Send test push**. A test notification should arrive within a few seconds.

**Android, Windows, Mac (Chrome, Edge, Firefox, Safari):** open the `https://` address, go to
**Settings → Push notifications**, tap **Turn on alerts on this device** and allow notifications.

Good to know:

- Each device is listed with **Rename** and **Remove**. A phone that deletes the home-screen icon or
  turns off notifications is removed automatically the next time an alarm is sent.
- **Tapping an alarm notification** opens the dashboard with an **Acknowledge** button (on Android and
  desktop browsers the notification itself has an *Acknowledge* button). That silences escalations,
  exactly like replying in the iMessage group.
- Push can't break through **Do Not Disturb / silent mode** the way a phone call can. Keep iMessage or
  Telegram on as well for alarms you must not miss, or allow PLC Center under Focus settings.
- The server's push key lives in `data/vapid_private.pem`. Keep it with your backups of `data/`; if it
  is lost, every device just has to tap **Turn on alerts** again.

## 7. Add your PLCs

Go to the **Devices** tab, unlock, and tap **+ Device**. Pick the type, give it a name, and enter its
address. Then open the device and tap **+ Tag** for each value you want to watch (name, address, units,
and optional scaling). Within a minute the device shows **online** and values appear on the Overview.

| Type | Host | Port (blank = default) | Tag address examples |
|---|---|---|---|
| **Allen-Bradley SLC / MicroLogix** | PLC IP, e.g. `192.168.1.10` | 44818 | `N7:6`, `F8:2`, `B3:0` |
| **Allen-Bradley ControlLogix / CompactLogix** | PLC IP | 44818 | tag names: `PumpFlow`, `Tank[0]` |
| **Siemens S7** (1200/1500/300) | PLC IP; Rack `0`, Slot `1` (S7-300: slot 2) | 102 | `DB6.REAL108`, `DB1.INT4`, `DB1.DBX0.0` |
| **Modbus TCP** | device IP; *Unit ID* (usually 1) | 502 | `HR4800`, `IR200`, `CO5`, `DI3`, `HR26.0` (1-based; bit 0 = LSB) |
| **OPC UA** | `opc.tcp://192.168.1.50:4840` (+ username/password and security if the server needs it) | 4840 | NodeIds: `ns=2;s=Pump.GPM`, `ns=3;i=1002` |
| **MQTT** | broker IP or name (+ username/password, TLS if needed) | 1883 (8883 with TLS) | a topic, e.g. `farm/tank/level`, plus an optional JSON path like `data.level` |

Tips:

- **Siemens S7-1200/1500:** in TIA Portal, allow **PUT/GET** access (CPU → Protection & Security) and turn
  off **Optimized block access** on the data blocks you read.
- **Modbus:** if 32-bit numbers look scrambled, toggle **Word swap** on the device.
  To watch one bit inside a holding or input register, use `HR26.0` / `IR10.15`
  (bit **0** is the least significant bit).
- **MQTT:** a device shows offline if no message arrives for *Offline if no message for (s)*
  (default 300 s).
- **Alarms:** in a tag, turn on **Alarm**, then set a **Low alarm (below)** and/or **High alarm (above)**
  value. You get a message when the value crosses the limit and a "CLEAR" when it comes back. If a
  device stops answering for 3 polls, you get a **COMM LOSS** message. **Settings → Alarm switches**
  lets you silence one tag quickly.
- **Overview:** tap **Customize** to choose which tags show, as value boxes or charts.

## 8. Put the icon on your iPhone home screen

On the iPhone, open the dashboard address in **Safari**, tap the **Share** button (square with an arrow),
then **Add to Home Screen** → **Add**. It opens full-screen like an app. (On Android/Chrome: menu → *Add
to Home screen*.)

## 9. Checking on it and fixing things

| Problem | What to do |
|---|---|
| Dashboard won't load | `launchctl kickstart -k gui/$(id -u)/com.plccommandcenter.web` |
| No values / device offline | Check the IP and port; make sure the Mac can reach the PLC (`ping 192.168.1.10`). The device card shows the last error. |
| iMessage test fails with "Not authorized" | Section 5b, Automation permission. |
| Replies don't acknowledge alarms | Section 5c, Full Disk Access, then restart the poller. |
| Telegram test fails | Re-check the token (Save token, then Find my chat); make sure the bot is still in the group. |
| After a Mac restart nothing runs | Turn on automatic login (section 1). |
| "Turn on alerts" is greyed out | Use the `https://` address; on iPhone open it from the home-screen icon (section 6b). |
| Test push says sent ✓ but nothing shows | Check the phone's notification settings for PLC Center (and Focus / Do Not Disturb). |

Logs live in `~/PLCCommandCenter/logs/` (`plccc_poller.log` is the most useful). To restart the alarm
service: `launchctl kickstart -k gui/$(id -u)/com.plccommandcenter.poller`.

**Updating** to a newer version: replace the project files (or `git pull`), then run
`scripts/install.sh` again. Your `.env`, database, devices and settings are kept.

**Removing it:** `scripts/uninstall.sh` stops and removes the background services (your data stays in
the folder; delete the folder to remove everything).

**Keep private:** the `.env` file (your password) and the `data/` folder (your readings, devices and
Telegram token). Never send those to anyone.

**Away from home:** never open port 8085 on your router. Use a Cloudflare tunnel (section 10, also
gives you the `https://` address push notifications need) or a VPN such as Tailscale.

## 10. HTTPS with a Cloudflare tunnel (free)

A Cloudflare tunnel gives the dashboard a real `https://` address (needed for push notifications)
without opening any port on your router. You need a free Cloudflare account and a domain on Cloudflare.

1. Cloudflare dashboard → **Zero Trust → Networks → Tunnels → Create a tunnel** → *Cloudflared* →
   name it (e.g. `plc`).
2. Install the connector it shows you on the PLC Command Center computer:
   - **Mac:** `brew install cloudflared`, then run the `sudo cloudflared service install <token>` line it shows.
   - **Windows:** download the Windows installer it links (or `winget install --id Cloudflare.cloudflared`),
     then run the `cloudflared.exe service install <token>` line in an Administrator PowerShell.
   - **Docker/Linux:** use the `docker run cloudflare/cloudflared … tunnel run --token <token>` line.
3. **Public Hostname**: subdomain e.g. `plc`, your domain, **Service** `HTTP` → `localhost:8085`.
4. Open `https://plc.yourdomain.com`. Done: use this address on your phones.

Optional but recommended: add a **Cloudflare Access** policy (Zero Trust → Access → Applications) so
only your email addresses can open the dashboard. Notifications still arrive (Apple/Google deliver
them straight to the phone); opening the dashboard or acknowledging from a notification needs a valid
Access sign-in, so set a long **session duration** (e.g. 1 month) on that application.

## 11. Installing on Windows

Works on Windows 10/11 and Windows Server 2019+. The PC must stay on and be on the same network as the PLCs.
iMessage is switched off automatically on Windows; alarms go out as push notifications and/or Telegram.

1. **Install Python 3.12** from <https://www.python.org/downloads/windows/>. In the installer tick
   **Add python.exe to PATH** (the *py launcher* is installed by default).
2. **Optional but recommended: NSSM** (a free tool that runs programs as Windows services and restarts
   them if they stop). Download it from <https://nssm.cc/download>, unzip, and copy `win64\nssm.exe` to
   `C:\Windows\System32` (or pass `-NssmPath C:\path\to\nssm.exe` below). Without NSSM the installer uses
   Windows Task Scheduler instead (starts at boot as SYSTEM and re-checks every 5 minutes).
3. **Get the project** into e.g. `C:\PLCCommandCenter` (download the ZIP from GitHub and extract it, or
   `git clone`).
4. Open **PowerShell as Administrator** (Start → type *PowerShell* → *Run as administrator*) and run:

   ```
   cd C:\PLCCommandCenter
   powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -OpenFirewall
   ```

   It creates the Python environment, installs the requirements, asks you to choose a dashboard
   password, creates the database, runs the self-tests, registers two services (**PLCCC-Poller** and
   **PLCCC-Web**), and checks they are running. `-OpenFirewall` lets other computers on your local
   network open port 8085 (leave it off if you only use the Cloudflare tunnel).
5. Open `http://localhost:8085`, add your PLCs (section 7), then set up the Cloudflare tunnel
   (section 10) and push notifications (section 6b) and/or Telegram (section 6).

Managing it on Windows:

| Task | Command (Administrator PowerShell) |
|---|---|
| Restart (NSSM) | `nssm restart PLCCC-Poller` / `nssm restart PLCCC-Web` |
| Restart (Task Scheduler) | `Stop-ScheduledTask PLCCC-Poller; Start-ScheduledTask PLCCC-Poller` |
| Logs | `C:\PLCCommandCenter\logs\plccc_poller.log`, `plccc_web.log`, `*.error.log` |
| Update | replace the files (or `git pull`), run `scripts\install.ps1` again (data and settings are kept) |
| Remove services | `powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Uninstall` |

**Don't run two copies against the same PLCs** (e.g. the Mac and a Windows PC at the same time): every
alarm would be sent twice. Move the `data\` folder (and `.env`) to the new machine instead, then turn
the old one off.

### Docker (Linux, or Windows/macOS with Docker Desktop)

Also included: `Dockerfile` + `docker-compose.yml` (iMessage off). Copy `.env.example` to `.env`, set
`DASHBOARD_PASSWORD`, then `docker compose up -d --build`. Data lives in `./data`; the dashboard is on
port 8085. Put a Cloudflare tunnel in front for `https://`.

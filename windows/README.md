# Batsy for Windows

A bat in the tray that lets Batsy (on the Fedora laptop) see, hear and act on your Windows PC, over Tailscale. It does
the same things as the Mac app ([../mac](../mac/README.md)). There's no pairing: the laptop knows this PC is you from
its Tailscale login.

## Easiest: the exe (no Python, no PowerShell)

1. Download **Batsy.exe**: on GitHub open **Actions → "Batsy for Windows (exe)"**, the newest green run, **Artifacts →
   Batsy-windows** (or **Releases** for a tagged version). Unzip it.
2. Sign in to **Tailscale** on the PC with your own account.
3. Double-click **Batsy.exe**. The bat appears in the tray (click **^** by the clock if it's hidden) and Settings opens.
   Press **Test connection**: it should say who you are (friend mode for a friend).

Windows may warn "unknown publisher" the first time: **More info → Run anyway**. To update, download the new exe and
replace the old one (close Batsy from the tray first). To remove it, quit it from the tray, delete the exe and
`%APPDATA%\Batsy`.

The steps below (install.ps1) are the same app, run from Python instead.

## On a friend's PC (friend mode)

A friend can install the same app on their own PC, signed in to **their own** Tailscale account. The laptop's owner
adds their login to Batsy's friends (`[files] senders` in `~/.config/batsy/config.toml` on the laptop). The app
then runs in friend mode:

- They get their own Batsy chat, with web search, voice and screenshots of their own screen.
- They get their own **brain**: tray → **My brain…**, the website's Brain tab, "remember that…", or `/note` in the bar.
  Only they see it.
- Batsy can't see or act on their PC, and none of the owner's data (vault, memories, mail, files) is reachable.
  Their chats run in a locked-down Claude: web search only, no MCP servers, and no CLAUDE.md or settings from the
  laptop.

## Install

1. Install **Tailscale** on the PC and sign in with **your own account** (the same one as the laptop).
2. Install **Python 3.10 or newer** from python.org (tick "Add to PATH") or from the Microsoft Store.
3. Copy this `windows` folder to the PC. Then, in PowerShell, from inside it:
   ```powershell
   powershell -ExecutionPolicy Bypass -File install.ps1
   ```
   The script:
   - makes a private Python environment (`.venv`) and installs what Batsy needs
   - adds Batsy to the Start menu, to Explorer's **Send to** menu, and to sign-in
   - starts Batsy

   Run it again to update. `install.ps1 -Uninstall` removes it all.
4. The bat appears in the tray (click **^** by the clock if it's hidden). Settings opens the first time. Check the
   laptop's address (`http://workstation:8765`) with **Test connection**.

If you want a single `Batsy.exe` that doesn't need Python, run `build.ps1` after installing.

| Do | Default keys | What happens |
|---|---|---|
| Talk | hold **Right Ctrl**, talk, let go | the PC's mic is used, and the answer shows on a card at the top of the screen |
| Batsy Space | mouse into the **top-right corner**, or **Ctrl+Alt+B** | everything on one screen: Batsy's controls, printer (with its camera), machines, music, today, and the company (money, open orders, print queue, activity). Esc closes it |
| Ask Batsy | **Ctrl+Alt+Space** | opens the command bar. Type, paste a picture (Ctrl+V) or attach a file (📎) |
| Ask about the screen / window / an area | **Ctrl+Alt+S** / **W** / **A** | the picture is attached and you ask your question |
| Send the clipboard | **Ctrl+Alt+V** | text, an image or a copied file |
| Copy text from an area | **Ctrl+Alt+T** | drag over anything and its text is copied. It's read on the PC (Windows OCR) and nothing is sent |
| Stop Batsy talking | **Ctrl+Alt+Q** | |
| A file in the bar + Enter | | sent to the laptop's inbox, like a Taildrop file |
| Explorer → right-click files → **Send to → Batsy (the laptop)** | | the same, without opening anything |
| `/note …` in the bar | | goes into your brain vault |
| Copy an error | | a card offers to explain it. Click it and Batsy answers |

While you hold the talk key, the laptop overlay mirrors the Windows app's listening state and live microphone level. Releasing the key or cancelling the recording clears the indicator. On the PC, the answer card shows a compact listening indicator and microphone-level bars, plus a progress indicator while Batsy is thinking.

## Customise everything (right-click the bat → Settings…)

- **Talk key.**
  - Choices: right Ctrl, right Alt, right Shift, Caps Lock, Scroll Lock, Pause, Insert, Menu, F13–F20, a mouse side
    button (`mouse x` / `mouse x2`), any key you record, or off.
  - Right Ctrl, right Alt and right Shift keep working normally. They only count as talking when you press them on
    their own.
  - Keys like Caps Lock and F13 stop doing their usual job while they're the talk key.
  - A mouse side button still does back / forward in a browser.
- **How talking works.**
  - Hold the key while you talk, or press once to start and again to send.
  - Set how short a press counts as a tap and is ignored. The default threshold is 0.15 seconds.
  - Esc cancels a recording.
- **Shortcuts.** Every action:
  - Click **Change**, then press the new keys. Esc cancels and Backspace turns it off.
  - **Off** and **Default** are next to each one, and **Reset all** restores them all.
  - A shortcut needs Ctrl, Alt or Win with it; F-keys can be used alone.
  - If you give two actions the same keys, the older one is cleared. The tray menu shows your current keys.
- **Answers.**
  - Read aloud on the PC with Windows' own voices, at a speed you choose (there's a Try button).
  - Also say them on the laptop.
  - Where the answer card appears (top, top right, bottom, bottom right) and how long long answers stay up.
- **What Batsy calls this PC.** For example "gaming PC".
- **Privacy.**
  - Let Batsy see what you're working on.
  - Offer to explain errors you copy.
  - Programs never to read, by their names in Task Manager → Details (password managers are already listed).
  - Pause for 30 minutes or 2 hours from the tray menu.
- **Start at sign-in.**

The settings are stored in `%APPDATA%\Batsy\settings.json` and the log is `batsy.log` in the same folder.

## What Batsy does with it

**Batsy knows what you're working on.**
- Every few seconds the app sends the program in front, its window title, the page's address (Chrome, Edge, Brave,
  Vivaldi, Opera, Firefox, Arc) and the text on screen.
- The text is read on the PC by Windows' own OCR, and only sent when it changes. No picture is sent for this.
- It skips the lock screen and the programs on the private list.
- So "what does this error mean?" is about the error on your PC.

**Batsy can act on the PC:**
- "copy that to my PC"
- "open the docs on my PC"
- "what's on my PC?" takes a fresh screenshot for Claude to look at.
- "tell me when the render finishes on my PC"
- "open this on the laptop" and "send this page to my PC" move a web page between the two.
- "what have I been doing on my PC today?"

When you're at the PC and not in front of the laptop, notifications come to the PC. Yes / no checks before risky
actions show **Yes** and **No** on the answer card. If the Mac and the PC are both running, Batsy uses the one you're
on, or the one you name.

## The code (`batsywin/`)

- `main.py`: the tray, the actions and Explorer's Send to
- `ui.py`: the answer card, the command bar and the area picker
- `settings.py`: the Settings window
- `hotkeys.py`: shortcuts and the talk key (`keyboard` and `mouse` packages)
- `talk.py`: push to talk
- `ambient.py`: screen awareness, the watcher and the smart clipboard
- `commands.py`: commands from the laptop
- `capture.py`: screenshots, Windows OCR and the browser's address
- `speech.py`: speaking on the PC
- `winapi.py`: the Win32 bits
- `config.py`: settings

On the laptop: `batsy/macapi.py`.

# Batsy for Mac

A bat in the menu bar that lets Batsy (on the Fedora laptop) see, hear and act on your Mac, over Tailscale.
There's no pairing: the laptop knows this Mac is you from its Tailscale login. There's a Windows version too, in
[../windows](../windows/README.md).

```bash
cd mac && ./build.sh install      # builds dist/Batsy.app, copies it to ~/Applications and opens it
```

**First run:**
1. Allow **Screen Recording**, **Accessibility** (for the talk key) and the **Microphone**. Settings has a button for
   each.
2. If you talk with fn, set System Settings → Keyboard → "Press 🌐 key to" → **Do Nothing**.
3. The laptop's address is `http://workstation:8765`. You can change it in Settings, which also has a Test connection
   button.

| Do | Default keys | What happens |
|---|---|---|
| Talk | hold **fn**, talk, let go | Batsy hears you through the Mac's mic, and the answer shows on a card |
| Ask Batsy | **⌥Space** | opens the command bar. Type, or drop a file or picture on it |
| Ask about the screen / window / an area | **⌥⇧S** / **⌥⇧W** / **⌥⇧A** | the picture is attached and you ask your question |
| Send the clipboard | **⌥⇧V** | text, an image or a copied file |
| Copy text from an area | **⌥⇧T** | drag over anything and its text is copied. It's read on the Mac and nothing is sent |
| Stop Batsy talking | **⌥⇧Esc** | |
| A file in the bar + Enter | | sent to the laptop's inbox, like a Taildrop file |
| `/note …` in the bar | | goes into your brain vault |
| Right-click selected text → Services | | **Ask Batsy** · **Remember with Batsy** · for a file, **Send to Batsy's laptop** |
| Copy an error | | a card offers to explain it. Click it and Batsy answers |

## Customise everything (Settings…)

- **Talk key.**
  - Choices: fn, right ⌥, right ⌘, right ⌃, right ⇧, a shortcut of your own (Shortcuts → Talk), or off.
  - The right-hand modifier keys keep working normally. They only count as talking when you press them on their own.
- **How talking works.**
  - Hold the key while you talk, or press once to start and again to send.
  - Set how short a press counts as a tap and is ignored.
  - Esc cancels a recording.
- **Shortcuts.** Every action, including Talk:
  - Click it, then press the new keys.
  - Esc cancels and ⌫ turns it off.
  - ↺ restores the default, and Reset all restores them all.
  - If you give two actions the same keys, the older one is cleared. The menu shows your current keys.
- **Answers.**
  - Read aloud on the Mac, at a speed you choose (there's a Try button).
  - Also say them on the laptop.
  - Where the answer card appears (top, top right, bottom, bottom right) and how long long answers stay up.
- **What Batsy calls this Mac.** For example "work Mac". This is the name Batsy uses for it.
- **Privacy.**
  - Let Batsy see what you're working on.
  - Offer to explain errors you copy.
  - Apps never to read (bundle IDs; password managers are already listed).
  - Pause for 30 minutes or 2 hours from the menu.
- **Start at login.**

The settings are stored with `defaults read dev.batsy.mac`. Shortcuts are saved as `shortcut.<action>` = [key code,
Carbon modifiers].

## What Batsy does with it

**Batsy knows what you're working on.**
- Every few seconds the app tells Batsy the app in front, its window title, the page's address and the text on screen.
- The text is read on the Mac by Apple's Vision, and only sent when it changes. No picture is sent for this.
- So "Batsy, what does this error mean?", said to the laptop or typed on the Mac, is about the error on your Mac.

**Batsy can act on the Mac:**
- "copy that to my Mac" puts its last answer, or any text, on the Mac's clipboard.
- "open the Raspberry Pi docs on my Mac".
- "what's on my Mac?" takes a fresh screenshot for Claude to look at.
- "tell me when the export finishes on my Mac": the Mac watches its own screen for the words.
- "open this on the laptop" and "send this page to my Mac" move a web page between the two.
- "what have I been doing on my Mac today?" gives time per app. It's also written into your daily note.

When you're at the Mac and not in front of the laptop, reminders and alerts come to the Mac as notifications instead of
being kept as "missed". Yes / no checks before risky actions get **Yes** and **No** buttons.

## The code

- `Shortcuts.swift`: shortcuts, the recorder and Carbon hot keys
- `PushToTalk.swift`: the talk key
- `CommandBar.swift`: the command bar
- `HUD.swift`: the answer card
- `Ambient.swift`: screen awareness, the watcher and the smart clipboard
- `CommandLoop.swift`: commands from the laptop, notifications and speech
- `Capture.swift`: screenshots and OCR
- `Prefs.swift`: settings
- `main.swift`: the menu and the Settings window

On the laptop: `batsy/macapi.py`.

# Batsy for Mac

A menu bar bat that gives Batsy (on the Fedora laptop) eyes, ears and hands on your Mac, over Tailscale.
No pairing: the laptop knows this Mac is you by its Tailscale login.

```bash
cd mac && ./build.sh install      # builds dist/Batsy.app, copies it to ~/Applications and opens it
```
First run: allow **Screen Recording**, **Accessibility** (for fn) and the **Microphone** (Settings has buttons for
each), and set System Settings → Keyboard → "Press 🌐 key to" → **Do Nothing**. The laptop's address is
`http://workstation:8765` (change it in Settings → Test connection).

| Do | What happens |
|---|---|
| **Hold fn**, talk, let go | Batsy hears you through the Mac's mic and the answer shows at the top of the screen |
| **⌥Space** | the command bar: type to Batsy. Drop a file or picture on it to attach it |
| **⌥⇧S** / **⌥⇧W** / **⌥⇧A** | ask about the whole screen / the window you're in / an area you drag over |
| **⌥⇧V** | ask about what's on the clipboard (text, an image or a copied file) |
| **⌥⇧T** | drag over anything: its text is copied (read on the Mac, nothing sent) |
| **⌥⇧Esc** | stop Batsy talking |
| a file in the bar + Enter | sent to the laptop: arrives in the inbox like a Taildrop file ("…just arrived") |
| `/note …` in the bar | straight into your brain vault's inbox |
| right-click selected text → Services | **Ask Batsy** · **Remember with Batsy** · (a file) **Send to Batsy's laptop** |

**Batsy knows what you're working on.** Every few seconds the app tells Batsy the app in front, its window title, the
page's address and the text on it (read on the Mac by Apple's Vision; no picture is sent for this, and only when it
changed). So "Batsy, what does this error mean?", said to the laptop or typed on the Mac, is about the error on your Mac.
It never reads password managers (Settings → "Never read these apps"); pause it from the menu for 30 minutes or 2 hours.

**Batsy can act on the Mac:** "copy that to my Mac" (its last answer, or any text, onto the Mac's clipboard) · "open
the Raspberry Pi docs on my Mac" · "what's on my Mac?" (a fresh screenshot, Claude looks) · "tell me when the export
finishes on my Mac" (the Mac watches its own screen for the words) · "what have I been doing on my Mac today?" (time per
app). Reminders, print alerts and call summaries come to the Mac as notifications when you're at the Mac and not in
front of the laptop, instead of being kept as "missed". Yes / no checks for risky actions get **Yes** and **No** buttons.

Laptop side: `batsy/macapi.py` (the API, documented at the top), the `look` and `mac` tools in `batsy/cortex_tools.py`.

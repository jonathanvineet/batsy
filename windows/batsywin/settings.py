"""Settings (from the tray icon): the laptop, the talk key, every shortcut, how answers show, privacy."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk

from batsywin import client, config, hotkeys, speech, ui, winapi
from batsywin.ui import ACCENT

_win: list = [None]


def open_settings():
    if _win[0] is not None and _win[0].winfo_exists():
        _win[0].deiconify()
        _win[0].lift()
        winapi.bring_to_front(_win[0])
        return
    w = tk.Toplevel(ui.root)
    _win[0] = w
    w.title("Batsy for Windows: Settings")
    w.geometry("620x560")
    w.minsize(560, 480)
    style = ttk.Style(w)
    try:
        style.theme_use("vista" if winapi.IS_WIN else "clam")
    except tk.TclError:
        pass
    nb = ttk.Notebook(w)
    nb.pack(fill="both", expand=True, padx=10, pady=10)

    def tab(name):
        f = ttk.Frame(nb, padding=14)
        nb.add(f, text=name)
        f.columnconfigure(1, weight=1)
        return f

    def note(parent, text, row, col=0, span=3):
        ttk.Label(parent, text=text, foreground="#666", wraplength=540, justify="left").grid(
            row=row, column=col, columnspan=span, sticky="w", pady=(2, 8))

    def check(parent, label, key, row, after=None):
        v = tk.BooleanVar(value=bool(config.get(key)))

        def changed():
            config.set(key, v.get())
            after and after(v.get())

        ttk.Checkbutton(parent, text=label, variable=v, command=changed).grid(row=row, column=0, columnspan=3,
                                                                             sticky="w", pady=3)
        return v

    # --- the laptop
    t = tab("Laptop")
    ttk.Label(t, text="Batsy's address").grid(row=0, column=0, sticky="w")
    host = tk.StringVar(value=config.get("host"))
    e = ttk.Entry(t, textvariable=host)
    e.grid(row=0, column=1, columnspan=2, sticky="ew", pady=3)
    e.bind("<FocusOut>", lambda _e: config.set("host", host.get().strip()))
    ttk.Label(t, text="What Batsy calls this PC").grid(row=1, column=0, sticky="w")
    dname = tk.StringVar(value=config.get("device_name"))
    e2 = ttk.Entry(t, textvariable=dname)
    e2.grid(row=1, column=1, columnspan=2, sticky="ew", pady=3)
    e2.bind("<FocusOut>", lambda _e: config.set("device_name", dname.get().strip() or "Windows PC"))
    result = ttk.Label(t, text="")

    def test():
        config.set("host", host.get().strip())
        config.set("device_name", dname.get().strip() or "Windows PC")
        result.config(text="Testing…")

        def run():
            try:
                me = client.who(fresh=True)
                if me.get("owner"):
                    client.call("/api/mac/state", timeout=8)
                    msg = "✅ Connected. Batsy knows this PC is you."
                else:
                    msg = (f"✅ Connected as {me.get('name') or 'a friend'} (friend mode): your own chat and brain, "
                           "nothing of the owner's.")
            except Exception as ex:
                msg = "❌ " + str(ex)
            ui.call(lambda: result.winfo_exists() and result.config(text=msg))

        threading.Thread(target=run, daemon=True).start()

    ttk.Button(t, text="Test connection", command=test).grid(row=2, column=0, sticky="w", pady=8)
    result.grid(row=2, column=1, columnspan=2, sticky="w")
    note(t, "The laptop's Tailscale name and Batsy's port: http://workstation:8765. Batsy knows who this PC is by "
            "its Tailscale account: the laptop's owner gets everything; a friend they've added gets friend mode.", 3)
    check(t, "Start Batsy when I sign in to Windows", "start_at_login", 4, after=winapi.start_at_login)

    # --- talking
    t = tab("Talking")
    ttk.Label(t, text="Talk key").grid(row=0, column=0, sticky="w")
    tk_var = tk.StringVar(value=config.get("talk_key") or "")
    names = list(config.TALK_KEYS)
    if tk_var.get() not in names:
        names.insert(0, tk_var.get())
    shown = {n: (n or "(off)") for n in names}
    combo = ttk.Combobox(t, values=[shown[n] for n in names], state="readonly", width=22)
    combo.set(shown.get(tk_var.get(), tk_var.get()))
    combo.grid(row=0, column=1, sticky="w", pady=3)

    def set_talk(name):
        config.set("talk_key", name)
        hotkeys.reload()
        combo.set(name or "(off)")

    combo.bind("<<ComboboxSelected>>", lambda _e: set_talk("" if combo.get() == "(off)" else combo.get()))

    def record_talk():
        rec.config(text="Press a key…")
        hotkeys.record_key(lambda n: ui.call(lambda: (rec.config(text="Record a key…"), n and set_talk(n))))

    rec = ttk.Button(t, text="Record a key…", command=record_talk)
    rec.grid(row=0, column=2, sticky="w", padx=6)
    note(t, "Right Ctrl, right Alt and right Shift still work as themselves: alone, they're talk. Caps Lock, F13–F20, "
            "Pause, Insert… stop doing their usual job while they're the talk key. Mouse side buttons (mouse x / x2) "
            "also still go back / forward in a browser.", 1)
    mode = tk.BooleanVar(value=bool(config.get("talk_toggle")))
    ttk.Radiobutton(t, text="Hold it while you talk", variable=mode, value=False,
                    command=lambda: config.set("talk_toggle", False)).grid(row=2, column=0, columnspan=3, sticky="w")
    ttk.Radiobutton(t, text="Press to start, press again to send", variable=mode, value=True,
                    command=lambda: config.set("talk_toggle", True)).grid(row=3, column=0, columnspan=3, sticky="w")
    ttk.Label(t, text="Ignore taps shorter than").grid(row=4, column=0, sticky="w", pady=(10, 0))
    hold_lbl = ttk.Label(t, text=f"{float(config.get('min_hold')):.2f} s")
    hold = ttk.Scale(t, from_=0.05, to=1.0, value=float(config.get("min_hold")),
                     command=lambda v: (config.set("min_hold", round(float(v), 2)),
                                        hold_lbl.config(text=f"{float(v):.2f} s")))
    hold.grid(row=4, column=1, sticky="ew", pady=(10, 0))
    hold_lbl.grid(row=4, column=2, sticky="w", pady=(10, 0))
    note(t, "Esc while recording cancels. Using the talk key with another key (Ctrl+C) isn't talking.", 5)

    # --- shortcuts
    t = tab("Shortcuts")
    labels = {}

    def refresh():
        for sid, lbl in labels.items():
            lbl.config(text=hotkeys.pretty(config.shortcut(sid)))

    def change(sid, btn):
        btn.config(text="Press keys…")

        def got(keys):
            def apply():
                btn.config(text="Change")
                if keys is None:
                    config.set_shortcut(sid, "")
                elif keys and hotkeys.valid_combo(keys):
                    config.set_shortcut(sid, keys)
                elif keys:
                    status.config(text=f"“{hotkeys.pretty(keys)}” needs Ctrl, Alt or Win with it (F-keys can go alone).")
                    return
                status.config(text="")
                hotkeys.reload()
                refresh()

            ui.call(apply)

        hotkeys.record_combo(got)

    for i, (sid, title, default) in enumerate(config.SHORTCUTS):
        ttk.Label(t, text=title).grid(row=i, column=0, sticky="w", pady=4)
        lbl = ttk.Label(t, text="", width=18, foreground=ACCENT)
        lbl.grid(row=i, column=1, sticky="w")
        labels[sid] = lbl
        b = ttk.Button(t, text="Change", width=9)
        b.config(command=lambda s=sid, b=b: change(s, b))
        b.grid(row=i, column=2, padx=3)
        ttk.Button(t, text="Off", width=5, command=lambda s=sid: (config.set_shortcut(s, ""), hotkeys.reload(),
                                                                 refresh())).grid(row=i, column=3, padx=3)
        ttk.Button(t, text="Default", width=8, command=lambda s=sid, d=default: (config.set_shortcut(s, d),
                                                                               hotkeys.reload(), refresh())
                   ).grid(row=i, column=4, padx=3)
    n = len(config.SHORTCUTS)
    status = ttk.Label(t, text="", foreground="#b0442c")
    status.grid(row=n, column=0, columnspan=5, sticky="w", pady=(8, 0))
    note(t, "Click Change, then press the new keys (Esc cancels, Backspace turns it off). They work in every app.",
         n + 1, span=5)

    def reset_all():
        config.set("shortcuts", dict(config.DEFAULTS["shortcuts"]))
        hotkeys.reload()
        refresh()

    ttk.Button(t, text="Reset all", command=reset_all).grid(row=n + 2, column=0, sticky="w")
    refresh()

    # --- answers
    t = tab("Answers")
    check(t, "Read answers aloud on this PC", "speak_here", 0)
    ttk.Label(t, text="Speed").grid(row=1, column=0, sticky="w")
    ttk.Scale(t, from_=-5, to=6, value=int(config.get("speech_rate") or 0),
              command=lambda v: config.set("speech_rate", int(round(float(v))))).grid(row=1, column=1, sticky="ew")
    ttk.Button(t, text="Try", command=lambda: speech.say("This is how fast I'll talk.")).grid(row=1, column=2, padx=6)
    check(t, "Also say answers out loud on the laptop", "speak_laptop", 2)
    ttk.Label(t, text="Answer card").grid(row=3, column=0, sticky="w", pady=(10, 0))
    places = {"Top": "top", "Top right": "topRight", "Bottom": "bottom", "Bottom right": "bottomRight"}
    pc = ttk.Combobox(t, values=list(places), state="readonly", width=14)
    pc.set(next((k for k, v in places.items() if v == config.get("hud_place")), "Top"))
    pc.grid(row=3, column=1, sticky="w", pady=(10, 0))

    def place(_e):
        config.set("hud_place", places[pc.get()])
        from batsywin import main

        main.APP.hud.flash("The answer card shows up here.", "▭")

    pc.bind("<<ComboboxSelected>>", place)
    ttk.Label(t, text="Keep long answers up for").grid(row=4, column=0, sticky="w", pady=(10, 0))
    secs_lbl = ttk.Label(t, text=f"{int(config.get('hud_seconds'))} s")
    ttk.Scale(t, from_=8, to=120, value=int(config.get("hud_seconds")),
              command=lambda v: (config.set("hud_seconds", int(float(v))), secs_lbl.config(text=f"{int(float(v))} s"))
              ).grid(row=4, column=1, sticky="ew", pady=(10, 0))
    secs_lbl.grid(row=4, column=2, sticky="w", pady=(10, 0))

    # --- privacy
    t = tab("Privacy")
    check(t, "Let Batsy see what I'm working on (app, window title, page, and the text on it, read on this PC)",
          "ambient", 0)
    check(t, "Offer to explain errors I copy", "smart_clipboard", 1)
    check(t, "Open Batsy Space when the mouse rests in the top-right corner (Esc closes it)", "space_corner", 20)
    ttk.Label(t, text="Never read these apps (program names, one per line):").grid(row=2, column=0, columnspan=3,
                                                                                sticky="w", pady=(10, 2))
    ex = tk.Text(t, height=9, width=40, font=("Consolas" if winapi.IS_WIN else "Courier", 9))
    ex.insert("1.0", "\n".join(config.get("excluded") or []))
    ex.grid(row=3, column=0, columnspan=3, sticky="nsew")

    def save_ex(_e=None):
        config.set("excluded", [x.strip().lower() for x in ex.get("1.0", "end").splitlines() if x.strip()])

    ex.bind("<FocusOut>", save_ex)
    note(t, "Password managers are on it already. Find a program's name in Task Manager → Details.", 4)

    # --- brain (friend mode: theirs)
    t = tab("Brain")
    note(t, "On a friend's PC, Batsy keeps its own brain for you: how it should answer you and what it knows about "
            "you. Only you see it, and none of it is the laptop owner's. Batsy adds to it when you tell it things "
            "(\"remember that…\", or /note in the bar).", 0)
    ttk.Button(t, text="Open my brain…", command=open_brain).grid(row=1, column=0, sticky="w", pady=6)

    def close():
        save_ex()
        config.set("host", host.get().strip())
        config.set("device_name", dname.get().strip() or "Windows PC")
        w.destroy()
        _win[0] = None

    w.protocol("WM_DELETE_WINDOW", close)
    winapi.bring_to_front(w)


_brain_win: list = [None]


def open_brain():
    """A friend's own brain: how Batsy answers them, and what it knows about them (one thing per line)."""
    if _brain_win[0] is not None and _brain_win[0].winfo_exists():
        _brain_win[0].lift()
        winapi.bring_to_front(_brain_win[0])
        return
    w = tk.Toplevel(ui.root)
    _brain_win[0] = w
    w.title("Batsy: my brain")
    w.geometry("560x560")
    f = ttk.Frame(w, padding=14)
    f.pack(fill="both", expand=True)
    f.columnconfigure(0, weight=1)
    f.rowconfigure(3, weight=1)
    mono = ("Segoe UI" if winapi.IS_WIN else "Helvetica", 10)
    ttk.Label(f, text="How Batsy should answer you").grid(row=0, column=0, sticky="w")
    instr = tk.Text(f, height=4, wrap="word", font=mono)
    instr.grid(row=1, column=0, sticky="ew", pady=(2, 10))
    ttk.Label(f, text="What Batsy knows about you (one thing per line)").grid(row=2, column=0, sticky="w")
    mem = tk.Text(f, height=14, wrap="word", font=mono)
    mem.grid(row=3, column=0, sticky="nsew", pady=(2, 10))
    row = ttk.Frame(f)
    row.grid(row=4, column=0, sticky="ew")
    status = ttk.Label(row, text="Loading…", foreground="#666")
    status.pack(side="left")
    save_btn = ttk.Button(row, text="Save", state="disabled")
    save_btn.pack(side="right")

    def alive():
        return w.winfo_exists()

    def show(b, msg):
        if not alive():
            return
        for box, val in ((instr, b.get("instructions") or ""), (mem, "\n".join(b.get("memories") or []))):
            box.delete("1.0", "end")
            box.insert("1.0", val)
        status.config(text=msg)
        save_btn.config(state="normal")

    def failed(msg):
        alive() and status.config(text="⚠ " + msg)

    def load():
        try:
            me = client.who(fresh=True)
            if me.get("owner"):
                return ui.call(failed, "This PC is the owner's: your brain is Batsy's own vault, not this.")
            b = client.brain()
            ui.call(show, b, f"{len(b.get('memories') or [])} things remembered.")
        except Exception as e:
            ui.call(failed, str(e))

    def save():
        save_btn.config(state="disabled")
        status.config(text="Saving…")
        i, m = instr.get("1.0", "end").strip(), mem.get("1.0", "end").strip()

        def run():
            try:
                b = client.save_brain(i, m)
                if b.get("error"):
                    raise client.BatsyError(b["error"])
                ui.call(show, b, f"Saved. {len(b.get('memories') or [])} things remembered.")
            except Exception as e:
                ui.call(failed, str(e))
                ui.call(lambda: alive() and save_btn.config(state="normal"))

        threading.Thread(target=run, daemon=True).start()

    save_btn.config(command=save)
    threading.Thread(target=load, daemon=True).start()
    winapi.bring_to_front(w)

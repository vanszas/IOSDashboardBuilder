import asyncio
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.house_arrest import HouseArrestService

import os

BUNDLE_ID = os.environ.get("IOS_BUNDLE_ID", "com.example.game")
REMOTE_PATH = "/Documents/FamilyFeud/Saved/duo_live_tune.ini"
LOCAL_SAVE = Path(r"D:\Debugger\duo_live_tune_saved.ini")

SECTIONS = [
    (
        "Cover Landscape (2034x1398)",
        [
            ("ffp.Duo.CoverLandscapeScale", 1.03, 0.50, 1.50, 0.01, "DPI Multiplier"),
            ("ffp.Duo.CoverLandscapeSidebarOffsetY", 36.0, -200.0, 300.0, 2.0, "Sidebar Navbar Y Offset"),
            ("ffp.Duo.CoverLandscapeContentOffsetX", 110.0, -300.0, 400.0, 5.0, "Modes/Quest/Options X"),
            ("ffp.Duo.CoverModeTabBarScale", 1.30, 0.50, 2.00, 0.02, "DUEL/SURVIVAL Tab Scale"),
            ("ffp.Duo.CoverModeTabBarOffsetX", 30.0, -300.0, 300.0, 5.0, "DUEL/SURVIVAL Tab X"),
            ("ffp.Duo.CoverLandscapeHomeSidePadding", 140.0, 0.0, 400.0, 5.0, "Home Center L/R Pad"),
            ("ffp.Duo.CoverLandscapeButtonScale", 1.10, 0.50, 2.00, 0.02, "Gameplay Sound/Set Scale"),
        ],
    ),
    (
        "Cover Portrait (1398x2034)",
        [
            ("ffp.Duo.CoverPortraitMinScale", 0.59, 0.35, 1.10, 0.01, "DPI Min Scale"),
            ("ffp.Duo.CoverPortraitTopSafeZonePx", 24.0, 0.0, 250.0, 2.0, "Top SafeZone (px)"),
            ("ffp.Duo.CoverBottomSafeZonePx", 68.0, 0.0, 200.0, 2.0, "Bottom SafeZone (px)"),
            ("ffp.Duo.HeaderOffsetX", -285.0, -500.0, 200.0, 5.0, "Currency Bar X Offset"),
            ("ffp.Duo.DailyLoginOffsetX", -120.0, -400.0, 200.0, 5.0, "Claim / DailyLogin X"),
            ("ffp.Duo.GameplayButtonScale", 1.30, 0.50, 2.00, 0.02, "Gameplay Sound/Set Scale"),
        ],
    ),
    (
        "Open Portrait / Book (2007x2853)",
        [
            ("ffp.Duo.OpenPortraitScale", 1.10, 0.60, 1.60, 0.01, "DPI Multiplier"),
            ("ffp.Duo.OpenPortraitDailyLoginOffsetX", -260.0, -500.0, 200.0, 5.0, "Claim / DailyLogin X"),
            ("ffp.Duo.OpenPortraitSteveOffsetX", 80.0, -300.0, 300.0, 5.0, "Steve X Offset"),
            ("ffp.Duo.OpenPortraitSteveOffsetY", 40.0, -300.0, 300.0, 5.0, "Steve Y Offset"),
        ],
    ),
    (
        "Global iPhone Duo",
        [
            ("ffp.Duo.PublicHandsScale", 1.16, 0.80, 1.80, 0.02, "Clapping Hands Scale X"),
        ],
    ),
]

ALL_PARAMS = [p for _, items in SECTIONS for p in items]

BG = "#181a20"
CARD = "#22252e"
FG = "#e8eaed"
MUTED = "#9aa0a6"
ACCENT = "#4c8dff"
OK_COLOR = "#34c759"
ERR_COLOR = "#ff453a"


def load_values() -> dict[str, float]:
    vals = {p[0]: p[1] for p in ALL_PARAMS}
    if LOCAL_SAVE.exists():
        for raw in LOCAL_SAVE.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k in vals:
                try:
                    vals[k] = float(v.strip())
                except ValueError:
                    pass
    return vals


def format_ini(vals: dict[str, float]) -> str:
    lines = ["# iPhone Duo live tune config (saved by TuneDuoUI.bat)"]
    for k, _, _, _, _, _ in ALL_PARAMS:
        lines.append(f"{k}={vals[k]:.3f}")
    return "\n".join(lines) + "\n"


async def push_ini_async(content: str) -> None:
    ld = await create_using_usbmux()
    ha = await HouseArrestService.create(ld, bundle_id=BUNDLE_ID, documents_only=True)
    await ha.set_file_contents(REMOTE_PATH, content.encode("utf-8"))


class DuoTunerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("iPhone Duo Live UI Tuner")
        self.root.geometry("820x820")
        self.root.configure(bg=BG)

        self.vals = load_values()
        self.auto_push = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Ready — drag sliders or type values")
        self.status_color = OK_COLOR
        self.scale_vars: dict[str, tk.DoubleVar] = {}
        self.entry_vars: dict[str, tk.StringVar] = {}
        self._suppress_trace = False
        self._debounce_job: str | None = None

        self._push_lock = threading.Lock()
        self._pending_payload: str | None = None
        self._push_event = threading.Event()
        self._worker = threading.Thread(target=self._push_worker, daemon=True)
        self._worker.start()

        self._build_ui()

    def _build_ui(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TCheckbutton", background=BG, foreground=FG)
        style.configure("TButton", padding=(10, 5))

        top = tk.Frame(self.root, bg=BG, padx=14, pady=10)
        top.pack(fill="x")

        tk.Label(
            top,
            text="iPhone Duo Live UI Tuner",
            bg=BG,
            fg=FG,
            font=("Segoe UI", 13, "bold"),
        ).pack(side="left")

        tk.Checkbutton(
            top,
            text="Auto-Push USB",
            variable=self.auto_push,
            bg=BG,
            fg=FG,
            selectcolor=CARD,
            activebackground=BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(18, 6))

        btn_bar = tk.Frame(top, bg=BG)
        btn_bar.pack(side="right")
        tk.Button(btn_bar, text="Push Now", command=self.push_now, bg=ACCENT, fg="white", relief="flat", padx=10, pady=4).pack(side="left", padx=3)
        tk.Button(btn_bar, text="Save INI", command=self.save_ini, bg=CARD, fg=FG, relief="flat", padx=10, pady=4).pack(side="left", padx=3)
        tk.Button(btn_bar, text="Copy", command=self.copy_values, bg=CARD, fg=FG, relief="flat", padx=10, pady=4).pack(side="left", padx=3)
        tk.Button(btn_bar, text="Reset", command=self.reset_defaults, bg="#3a282a", fg="#ff8a80", relief="flat", padx=10, pady=4).pack(side="left", padx=3)

        self.status_label = tk.Label(
            self.root,
            textvariable=self.status_var,
            bg="#12141a",
            fg=OK_COLOR,
            anchor="w",
            padx=14,
            pady=5,
            font=("Consolas", 9),
        )
        self.status_label.pack(fill="x", side="bottom")

        container = tk.Frame(self.root, bg=BG)
        container.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        canvas = tk.Canvas(container, bg=BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=BG)

        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas_win = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(canvas_win, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))

        for section_title, items in SECTIONS:
            card = tk.Frame(inner, bg=CARD, padx=12, pady=8)
            card.pack(fill="x", pady=5, padx=4)

            tk.Label(
                card,
                text=section_title,
                bg=CARD,
                fg=ACCENT,
                font=("Segoe UI", 10, "bold"),
                anchor="w",
            ).pack(fill="x", pady=(0, 6))

            for key, default, lo, hi, step, label in items:
                self._build_row(card, key, lo, hi, step, label)

    def _build_row(self, parent: tk.Widget, key: str, lo: float, hi: float, step: float, label: str) -> None:
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=3)

        tk.Label(
            row,
            text=label,
            bg=CARD,
            fg=FG,
            width=24,
            anchor="w",
            font=("Segoe UI", 9),
        ).pack(side="left")

        dvar = tk.DoubleVar(value=self.vals[key])
        svar = tk.StringVar(value=f"{self.vals[key]:.2f}")
        self.scale_vars[key] = dvar
        self.entry_vars[key] = svar

        def on_slider(raw: str, k: str = key) -> None:
            if self._suppress_trace:
                return
            try:
                v = float(raw)
            except ValueError:
                return
            self.vals[k] = v
            self._suppress_trace = True
            self.entry_vars[k].set(f"{v:.2f}")
            self._suppress_trace = False
            self._schedule_push()

        scale = tk.Scale(
            row,
            from_=lo,
            to=hi,
            resolution=step,
            orient="horizontal",
            variable=dvar,
            command=on_slider,
            showvalue=False,
            bg=CARD,
            fg=FG,
            troughcolor="#12141a",
            activebackground=ACCENT,
            highlightthickness=0,
            bd=0,
            length=290,
        )
        scale.pack(side="left", fill="x", expand=True, padx=(4, 8))

        tk.Button(
            row,
            text="-",
            width=2,
            bg="#2f3440",
            fg=FG,
            relief="flat",
            command=lambda k=key, st=step: self._nudge(k, -st),
        ).pack(side="left", padx=1)

        entry = tk.Entry(
            row,
            textvariable=svar,
            width=8,
            bg="#12141a",
            fg=FG,
            insertbackground=FG,
            relief="flat",
            justify="right",
            font=("Consolas", 9),
        )
        entry.pack(side="left", padx=3, ipady=2)

        def apply_entry(_event=None, k: str = key, lo_v: float = lo, hi_v: float = hi) -> None:
            try:
                v = float(self.entry_vars[k].get().strip())
            except ValueError:
                self.entry_vars[k].set(f"{self.vals[k]:.2f}")
                return
            self.vals[k] = v
            self._suppress_trace = True
            self.scale_vars[k].set(max(lo_v, min(hi_v, v)))
            self.entry_vars[k].set(f"{v:.2f}")
            self._suppress_trace = False
            self._schedule_push()

        entry.bind("<Return>", apply_entry)
        entry.bind("<FocusOut>", apply_entry)

        tk.Button(
            row,
            text="+",
            width=2,
            bg="#2f3440",
            fg=FG,
            relief="flat",
            command=lambda k=key, st=step: self._nudge(k, st),
        ).pack(side="left", padx=1)

    def _nudge(self, key: str, delta: float) -> None:
        v = round(self.vals[key] + delta, 3)
        self.vals[key] = v
        self._suppress_trace = True
        self.scale_vars[key].set(v)
        self.entry_vars[key].set(f"{v:.2f}")
        self._suppress_trace = False
        self._schedule_push()

    def _schedule_push(self) -> None:
        if not self.auto_push.get():
            return
        if self._debounce_job is not None:
            self.root.after_cancel(self._debounce_job)
        self._debounce_job = self.root.after(180, self.push_now)

    def push_now(self) -> None:
        self._debounce_job = None
        payload = format_ini(self.vals)
        with self._push_lock:
            self._pending_payload = payload
        self._push_event.set()
        self._set_status("Pushing to iPhone Duo over USB...", MUTED)

    def _push_worker(self) -> None:
        while True:
            self._push_event.wait()
            while True:
                with self._push_lock:
                    payload = self._pending_payload
                    self._pending_payload = None
                if payload is None:
                    self._push_event.clear()
                    break
                try:
                    asyncio.run(push_ini_async(payload))
                    self.root.after(0, lambda: self._set_status("OK — Live tuned on iPhone Duo", OK_COLOR))
                except Exception as exc:
                    msg = f"USB ERROR: {exc}"
                    self.root.after(0, lambda m=msg: self._set_status(m, ERR_COLOR))

    def _set_status(self, text: str, color: str) -> None:
        self.status_var.set(text)
        self.status_label.configure(fg=color)

    def save_ini(self) -> None:
        text = format_ini(self.vals)
        LOCAL_SAVE.write_text(text, encoding="utf-8")
        self._set_status(f"Saved -> {LOCAL_SAVE}", OK_COLOR)

    def copy_values(self) -> None:
        text = format_ini(self.vals)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._set_status("Copied all values to clipboard", OK_COLOR)

    def reset_defaults(self) -> None:
        self._suppress_trace = True
        for key, default, _, _, _, _ in ALL_PARAMS:
            self.vals[key] = default
            self.scale_vars[key].set(default)
            self.entry_vars[key].set(f"{default:.2f}")
        self._suppress_trace = False
        self.push_now()


def main() -> int:
    root = tk.Tk()
    DuoTunerApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

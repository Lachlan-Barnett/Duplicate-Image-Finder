"""Duplicate Image Finder: the window. Run: py duplicate_image_finder.py [folder ...]"""
import io
import os
import queue
import re
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

import finder
import phone

CARDS_SHOWN = 60
COLUMNS = {"#0": ("Best one to keep", 230), "kind": ("Match", 80), "count": ("Files", 60)}


def name_order(group):
    """IMG_2 before IMG_10, like File Explorer."""
    name = os.path.basename(group[0].path).lower()
    return [(1, 0, part) if n % 2 == 0 else (0, int(part), "") for n, part in enumerate(re.split(r"([0-9]+)", name)) if part]


SORTS = {"#0": name_order, "kind": lambda group: not finder.is_exact(group), "count": len}


class App(tk.Tk):
    def __init__(self, folders):
        super().__init__()
        self.title("Duplicate Image Finder")
        self.iconbitmap(default=sys.executable if getattr(sys, "frozen", False) else os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
        self.geometry("1150x720")
        self.minsize(800, 500)
        self.folders = [os.path.abspath(f) for f in folders]
        self.groups, self.ticked, self.pictures = [], set(), []
        self.sorting = None  # (column, reversed)
        self.messages, self.stop, self.busy = queue.Queue(), threading.Event(), False
        self.lookalikes = tk.BooleanVar(value=True)

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.add_button = ttk.Button(top, text="Add folder", command=self.add_folder)
        self.phone_button = ttk.Button(top, text="Add phone", command=self.add_phone)
        self.clear_button = ttk.Button(top, text="Clear", command=self.clear_folders)
        self.option = ttk.Checkbutton(top, text="Include lookalikes", variable=self.lookalikes)
        self.scan_button = ttk.Button(top, text="Scan", command=self.scan)
        for widget in (self.add_button, self.phone_button, self.clear_button, self.option, self.scan_button):
            widget.pack(side="left", padx=(0, 8))
        self.folder_label = ttk.Label(top)
        self.folder_label.pack(side="left", fill="x")

        bottom = ttk.Frame(self, padding=8)
        bottom.pack(side="bottom", fill="x")
        self.status = ttk.Label(bottom, text="Add a folder, then press Scan.")
        self.status.pack(side="left")
        self.remove_button = ttk.Button(bottom, text="Remove ticked", command=self.remove)
        self.remove_button.pack(side="right")
        self.tick_button = ttk.Button(bottom, text="Tick all extra copies", command=lambda: self.tick_all(finder.extra_copies))
        self.tick_button.pack(side="right", padx=8)
        self.smaller_button = ttk.Button(bottom, text="Tick smaller copies",
                                         command=lambda: self.tick_all(finder.smaller_copies))
        self.smaller_button.pack(side="right")
        self.rest_button = ttk.Button(bottom, text="Tick all but suggested",
                                      command=lambda: self.tick_all(finder.all_but_best))
        self.rest_button.pack(side="right", padx=8)

        middle = ttk.PanedWindow(self, orient="horizontal")
        middle.pack(fill="both", expand=True, padx=8)
        left = ttk.Frame(middle)
        self.tree = ttk.Treeview(left, columns=("kind", "count"), selectmode="browse")
        for column, (text, width) in COLUMNS.items():
            self.tree.heading(column, text=text, command=lambda column=column: self.sort_by(column))
            self.tree.column(column, width=width, stretch=column == "#0")
        bar = ttk.Scrollbar(left, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.show_group())
        middle.add(left, weight=1)

        right = ttk.Frame(middle)
        self.canvas = tk.Canvas(right, highlightthickness=0)
        bar = ttk.Scrollbar(right, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.cards = ttk.Frame(self.canvas)
        self.canvas.create_window(0, 0, window=self.cards, anchor="nw")
        self.cards.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind_all("<MouseWheel>", self.wheel)
        middle.add(right, weight=3)

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()

    def wheel(self, event):
        if str(event.widget).startswith(str(self.canvas)):
            self.canvas.yview_scroll(-event.delta // 120, "units")

    def close(self):
        self.stop.set()
        self.destroy()

    def add_folder(self):
        folder = filedialog.askdirectory(parent=self)
        if folder and os.path.abspath(folder) not in self.folders:
            self.folders.append(os.path.abspath(folder))
        self.refresh()

    def add_phone(self):
        found = phone.names()
        if not found:
            messagebox.showinfo("No phone found", "Plug the phone in by USB and unlock it. On Android, choose "
                                "File transfer. On an iPhone, tap Trust. Then try again.", parent=self)
        self.folders += [name for name in found if name not in self.folders]
        self.refresh()

    def clear_folders(self):
        self.folders = []
        self.refresh()

    def refresh(self):
        self.folder_label["text"] = "   ".join(self.folders) or "No folder chosen"
        for widget in (self.add_button, self.phone_button, self.clear_button, self.option):
            widget["state"] = "disabled" if self.busy else "normal"
        self.scan_button["text"] = "Stop" if self.busy else "Scan"
        self.scan_button["state"] = "normal" if self.folders else "disabled"
        for widget in (self.tick_button, self.smaller_button, self.rest_button):
            widget["state"] = "normal" if self.groups and not self.busy else "disabled"
        self.remove_button["state"] = "normal" if self.ticked and not self.busy else "disabled"
        self.remove_button["text"] = f"Remove {len(self.ticked)} ticked"

    def scan(self):
        if self.busy:
            self.stop.set()
            return
        self.busy, self.groups, self.ticked = True, [], set()
        self.stop.clear()
        self.fill_list()
        folders, lookalikes = list(self.folders), self.lookalikes.get()

        def work():
            try:
                found = finder.find_groups(
                    folders, lookalikes, lambda *step: self.messages.put(("step", step)), self.stop.is_set)
                self.messages.put(("done", found))
            except finder.Cancelled:
                self.messages.put(("stopped", None))
            except Exception as error:
                self.messages.put(("failed", str(error)))

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self.poll)

    def poll(self):
        step = None
        while not self.messages.empty():
            kind, value = self.messages.get()
            if kind == "step":
                step = value
                continue
            self.busy = False
            if kind == "removed":
                self.finish_remove(*value)
                return
            if kind == "done":
                self.groups = value
                self.sort_groups()
                spare = sum(p.size for g in value for p in finder.extra_copies(g)) / 1e6
                exact = sum(finder.is_exact(g) for g in value)
                self.status["text"] = (f"{exact} exact and {len(value) - exact} lookalike groups. "
                                       f"Extra copies use {spare:,.0f} MB.")
            else:
                self.status["text"] = "Stopped." if kind == "stopped" else f"Scan failed: {value}"
            self.fill_list()
            return
        if step:
            text, done, total = step
            self.status["text"] = f"{text}: {done:,} of {total:,}" if total else f"{text}..."
        self.after(100, self.poll)

    def sort_by(self, column):
        if not self.groups:
            return
        backwards = column == "count"  # most files first
        self.sorting = (column, not backwards if self.sorting == (column, backwards) else backwards)
        chosen = self.tree.selection()
        group = self.groups[int(chosen[0])] if chosen else self.groups[0]
        self.sort_groups()
        self.fill_list(next(n for n, g in enumerate(self.groups) if g is group))

    def sort_groups(self):
        for column, (text, _) in COLUMNS.items():
            arrow = ""
            if self.sorting and self.sorting[0] == column:
                arrow = " \u25bc" if self.sorting[1] else " \u25b2"
            self.tree.heading(column, text=text + arrow)
        if self.sorting:
            self.groups.sort(key=SORTS[self.sorting[0]], reverse=self.sorting[1])

    def fill_list(self, select=0):
        self.tree.delete(*self.tree.get_children())
        for number, group in enumerate(self.groups):
            kind = "Exact" if finder.is_exact(group) else "Lookalike"
            self.tree.insert("", "end", iid=str(number), text=os.path.basename(group[0].path), values=(kind, len(group)))
        if self.groups:
            row = str(min(select, len(self.groups) - 1))
            self.tree.selection_set(row)
            self.tree.see(row)
        else:
            self.show_group()
        self.refresh()

    def show_group(self):
        for child in self.cards.winfo_children():
            child.destroy()
        self.pictures = []
        self.canvas.yview_moveto(0)
        chosen = self.tree.selection()
        if not chosen:
            return
        group = self.groups[int(chosen[0])]
        across = max(1, self.canvas.winfo_width() // 270)
        for number, photo in enumerate(group[:CARDS_SHOWN]):
            card = ttk.Frame(self.cards, padding=8)
            card.grid(row=number // across, column=number % across, sticky="n")
            try:
                if photo.phone_id and not photo.preview:
                    raise OSError  # reading it from the phone here would freeze the window
                with Image.open(io.BytesIO(photo.preview) if photo.preview else photo.path) as image:
                    picture = ImageTk.PhotoImage(finder.make_preview(image))
                self.pictures.append(picture)
                label = ttk.Label(card, image=picture)
            except Exception:
                label = ttk.Label(card, text="No preview")
            label.pack()
            label.bind("<Double-Button-1>", lambda _, photo=photo: self.open_photo(photo))
            tick = tk.BooleanVar(card, value=photo.path in self.ticked)
            box = ttk.Checkbutton(card, text="Remove", variable=tick,
                                  command=lambda path=photo.path, tick=tick: self.set_tick(path, tick.get()))
            box.tick = tick  # keeps the variable alive
            if photo.converted:
                box["state"], box["text"] = "disabled", "Can't remove: phone sent a converted copy"
            box.pack(anchor="w")
            note = "Suggested keep\n" if number == 0 else ""
            size = f"{photo.width} x {photo.height}, " if photo.width else ""
            ttk.Label(card, wraplength=240,
                      text=f"{note}{photo.path}\n{size}{photo.size / 1e6:.2f} MB").pack(anchor="w")
        if len(group) > CARDS_SHOWN:
            ttk.Label(self.cards, text=f"{len(group) - CARDS_SHOWN} more not shown").grid(columnspan=across)

    def open_photo(self, photo):
        try:
            path = photo.path
            if photo.phone_id:
                path = phone.save(phone.read(photo.phone_id), os.path.basename(path), photo.mtime, tempfile.mkdtemp())
            os.startfile(path)
        except OSError as error:
            messagebox.showwarning("Can't open this photo", str(error), parent=self)

    def set_tick(self, path, on):
        (self.ticked.add if on else self.ticked.discard)(path)
        self.refresh()

    def tick_all(self, choose):
        self.ticked |= {p.path for group in self.groups for p in choose(group)}
        if choose == finder.all_but_best:
            self.ticked -= {group[0].path for group in self.groups}
        self.show_group()
        self.refresh()

    def remove(self):
        going, skipped = [], 0
        for group in self.groups:
            chosen = [p for p in group if p.path in self.ticked]
            safe = finder.safe_to_remove(group, self.ticked) if chosen else []
            going += safe
            skipped += len(chosen) - len(safe)
        warning = (f"\n\n{skipped} will be skipped: every photo in the group is ticked, "
                   "a file changed since the scan, or the phone only sent a converted copy." if skipped else "")
        if not going:
            messagebox.showwarning("Nothing removed", "No ticked photo is safe to remove." + warning, parent=self)
            return
        on_phone = [p for p in going if p.phone_id]
        on_pc = [p for p in going if not p.phone_id]
        folder = None
        if on_phone:
            messagebox.showinfo("Choose a folder", "Phones have no Recycle Bin, so each photo is saved to this PC and "
                                "checked before it's deleted from the phone.\n\nNext, choose where to save them.",
                                parent=self)
            folder = filedialog.askdirectory(parent=self, title="Where should photos from the phone be saved?")
            if not folder:
                return
        plan = [f"Move {len(on_pc)} photos ({sum(p.size for p in on_pc) / 1e6:,.0f} MB) to the Recycle Bin."] if on_pc else []
        if on_phone:
            plan.append(f"Save {len(on_phone)} photos ({sum(p.size for p in on_phone) / 1e6:,.0f} MB) to {folder}, "
                        "then delete them from the phone for good.")
        if not messagebox.askyesno("Remove photos?", "\n\n".join(plan) + warning, parent=self):
            return
        left = finder.recycle([p.path for p in on_pc], self.winfo_id())
        gone = {p.path for p in on_pc} - set(left)
        if not on_phone:
            self.finish_remove(gone, len(left))
            return
        paths = {p.path for p in going}
        jobs = [(p, [k for k in group if k.path not in paths]) for group in self.groups for p in group
                if p.phone_id and p.path in paths]
        self.busy = True
        self.stop.clear()
        self.refresh()

        def work():
            try:
                for done, (photo, keepers) in enumerate(jobs, 1):
                    if self.stop.is_set():
                        break
                    self.messages.put(("step", ("Saving and removing phone photos", done, len(jobs))))
                    if finder.move_off_phone(photo, keepers, folder):
                        gone.add(photo.path)
            finally:
                self.messages.put(("removed", (gone, len(going) - len(gone))))

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self.poll)

    def finish_remove(self, gone, left):
        row = int((self.tree.selection() or ["0"])[0])
        self.groups = [g for g in ([p for p in group if p.path not in gone] for group in self.groups) if len(g) > 1]
        self.ticked -= gone
        self.status["text"] = f"Removed {len(gone)}." + (f" {left} could not be removed." if left else "")
        self.fill_list(row)


if __name__ == "__main__":
    App(sys.argv[1:]).mainloop()

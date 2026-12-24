"""Finds duplicate and lookalike images. No window code here, so it can be tested on its own."""
import ctypes
import hashlib
import os
import re
import stat
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PIL import Image, ImageOps, ImageStat

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic"}
SKIP_FOLDERS = {"$recycle.bin", "system volume information", "node_modules", "appdata"}
ONLINE_ONLY = 0x400000  # Windows marks OneDrive files that aren't downloaded; reading one downloads it
LOOKALIKE_LIMIT = 12  # how many of the 256 fingerprint bits may differ


@dataclass
class Photo:
    path: str
    size: int
    mtime: int
    digest: str = ""
    fingerprint: int | None = None
    width: int = 0
    height: int = 0


class Cancelled(Exception):
    pass


def list_photos(folders):
    seen, photos = set(), []
    for folder in folders:
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_FOLDERS and not d.startswith(".")]
            for name in files:
                if os.path.splitext(name)[1].lower() not in EXTENSIONS:
                    continue
                path = os.path.normpath(os.path.join(root, name))
                try:
                    info = os.stat(path)
                except OSError:
                    continue
                # The same file can turn up twice through overlapping folders or hard links.
                key = (info.st_dev, info.st_ino)
                if key in seen or getattr(info, "st_file_attributes", 0) & ONLINE_ONLY or not info.st_size:
                    continue
                seen.add(key)
                photos.append(Photo(path, info.st_size, info.st_mtime_ns))
    return photos


def hash_file(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read_fingerprint(photo):
    """Shrink to 17x16 grey and note whether each pixel is brighter than the next one."""
    try:
        with Image.open(photo.path) as image:
            photo.width, photo.height = image.size
            if image.getexif().get(274, 1) >= 5:  # stored sideways
                photo.width, photo.height = photo.height, photo.width
            image.draft("L", (128, 128))
            small = ImageOps.exif_transpose(image).convert("RGBA")
            backing = Image.new("RGBA", small.size, "white")
            grey = Image.alpha_composite(backing, small).convert("L").resize((17, 16), Image.Resampling.BOX)
    except Exception:  # broken or unsupported image: it can still match as an exact copy
        return
    if ImageStat.Stat(grey).stddev[0] < 4:
        return  # nearly blank images all look the same
    pixels = grey.tobytes()
    bits = 0
    for row in range(16):
        for column in range(16):
            at = row * 17 + column
            bits = bits << 1 | (pixels[at] > pixels[at + 1])
    photo.fingerprint = bits


def keep_order(photo):
    """The best one to keep sorts first: biggest picture, then a real name over IMG_1234 or 'photo (1)'."""
    name = os.path.splitext(os.path.basename(photo.path))[0]
    camera_name = bool(re.fullmatch(r"(IMG|DSC|DSCN|PXL|MVIMG|\d)[\d_\-~ ]*", name, re.I))
    copy_name = bool(re.search(r"\(\d+\)$|\bcopy\b", name, re.I))
    return (-photo.width * photo.height, copy_name, camera_name, photo.mtime, photo.path.lower())


def find_groups(folders, lookalikes=True, progress=lambda text, done, total: None, cancelled=lambda: False):
    """Return groups of two or more photos, best one first."""
    def run(work, items, text):
        with ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as pool:
            for done, _ in enumerate(pool.map(work, items), 1):
                if cancelled():
                    pool.shutdown(cancel_futures=True)
                    raise Cancelled
                progress(text, done, len(items))

    progress("Listing images", 0, 0)
    photos = list_photos(folders)
    by_size = defaultdict(list)
    for photo in photos:
        by_size[photo.size].append(photo)

    def digest(photo):
        try:
            photo.digest = hash_file(photo.path)
        except OSError:
            pass

    run(digest, [p for same in by_size.values() if len(same) > 1 for p in same], "Checking for exact copies")
    exact = defaultdict(list)
    for photo in photos:
        exact[photo.digest or photo.path].append(photo)
    sets = list(exact.values())
    wanted = sets if lookalikes else [same for same in sets if len(same) > 1]
    run(read_fingerprint, [same[0] for same in wanted], "Comparing pictures")
    for same in sets:
        for photo in same[1:]:
            photo.fingerprint, photo.width, photo.height = same[0].fingerprint, same[0].width, same[0].height

    if lookalikes:
        # Compare with the first picture of each group only, so a chain of small changes can't join different photos.
        # shortcut: compares every pair, fine to about 20,000 images; use a BK-tree beyond that.
        merged = []
        sets.sort(key=lambda same: keep_order(same[0]))
        for done, same in enumerate(sets, 1):
            if cancelled():
                raise Cancelled
            mark = same[0].fingerprint
            home = None
            if mark is not None:
                home = next((g for m, g in merged if m is not None and (m ^ mark).bit_count() <= LOOKALIKE_LIMIT), None)
            if home is None:
                merged.append((mark, list(same)))
            else:
                home.extend(same)
            if done % 200 == 0:
                progress("Matching lookalikes", done, len(sets))
        sets = [group for _, group in merged]
    groups = [sorted(group, key=keep_order) for group in sets if len(group) > 1]
    return sorted(groups, key=lambda group: (not is_exact(group), group[0].path.lower()))


def is_exact(group):
    return bool(group[0].digest) and all(p.digest == group[0].digest for p in group)


def extra_copies(group):
    """Every exact copy after the first of its kind. Lookalikes are never included."""
    seen, extra = set(), []
    for photo in group:
        if photo.digest and photo.digest in seen:
            extra.append(photo)
        seen.add(photo.digest)
    return extra


def unchanged(photo):
    try:
        info = os.stat(photo.path)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and (info.st_size, info.st_mtime_ns) == (photo.size, photo.mtime)


def safe_to_remove(group, ticked):
    """The ticked photos that can go. None can if no unticked, unchanged photo would be left."""
    chosen = [p for p in group if p.path in ticked]
    if not any(unchanged(p) for p in group if p.path not in ticked):
        return []
    return [p for p in chosen if unchanged(p)]


class _FileOperation(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_void_p),
                ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("aborted", ctypes.c_int),
                ("mappings", ctypes.c_void_p), ("title", ctypes.c_wchar_p)]


def recycle(paths, window=None):
    """Send files to the Recycle Bin. Windows asks first if a drive has no bin. Returns the paths still there."""
    if paths:
        names = ctypes.create_unicode_buffer("\0".join(paths) + "\0")
        # allow undo, don't ask for each file, no error pop-ups, but warn before a permanent delete
        flags = 0x0040 | 0x0010 | 0x0400 | 0x4000
        job = _FileOperation(window, 3, ctypes.addressof(names), None, flags, 0, None, None)
        ctypes.windll.shell32.SHFileOperationW(ctypes.byref(job))
    return [path for path in paths if os.path.exists(path)]

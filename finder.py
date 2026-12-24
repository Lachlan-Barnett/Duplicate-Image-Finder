"""Finds duplicate and lookalike images. No window code here, so it can be tested on its own."""
import ctypes
import hashlib
import io
import os
import re
import stat
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import pillow_heif
from PIL import Image, ImageOps, ImageStat

import phone

pillow_heif.register_heif_opener()

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
SKIP_FOLDERS = {"$recycle.bin", "system volume information", "node_modules", "appdata"}
ONLINE_ONLY = 0x400000  # Windows marks OneDrive files that aren't downloaded; reading one downloads it
LOOKALIKE_LIMIT = 12  # how many of the 256 fingerprint bits may differ
COLOUR_LIMIT = 16  # how far (out of 255) any area's colour may differ in the same shot. Real copies reach 9, edits start near 60


@dataclass
class Photo:
    path: str
    size: int
    mtime: int
    digest: str = ""
    fingerprint: int | None = None
    width: int = 0
    height: int = 0
    phone_id: list | None = None  # set when the photo is on a phone
    converted: bool = False  # the phone sent a converted copy, not the original
    taken: tuple | None = None  # camera and exact time, when the camera saved fractions of a second
    colours: bytes = b""
    preview: bytes = b""  # phone photos only, so showing them doesn't read the phone again


class Cancelled(Exception):
    pass


def list_photos(folders, tick=lambda found: None):
    seen, photos = set(), []
    for folder in folders:
        if folder.startswith(phone.PREFIX):
            for path, ids, size, modified in phone.files(folder, EXTENSIONS, lambda: tick(len(photos))):
                photos.append(Photo(path, size, modified, phone_id=ids))
            continue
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


def read_phone(photo):
    data = phone.read(photo.phone_id)
    # Phones that store HEIC can hand Windows a JPG instead, and then the size they reported is only a guess.
    photo.converted = len(data) != photo.size
    return data


def picture_file(photo):
    """What Pillow should open."""
    return io.BytesIO(read_phone(photo)) if photo.phone_id else photo.path


def make_preview(image):
    image.draft("RGB", (480, 480))
    image = ImageOps.exif_transpose(image).convert("RGBA")
    image.thumbnail((240, 240))
    return image


def read_fingerprint(photo):
    """Shrink to 17x16 grey and note whether each pixel is brighter than the next one."""
    try:
        source = picture_file(photo)
        with Image.open(source) as image:
            photo.width, photo.height = image.size
            exif = image.getexif()
            details = exif.get_ifd(0x8769)
            if details.get(36867) and details.get(37521):
                photo.taken = (exif.get(272), details[36867], str(details[37521]).strip())
            if exif.get(274, 1) >= 5:  # stored sideways
                photo.width, photo.height = photo.height, photo.width
            image.draft("RGB", (128, 128))
            small = ImageOps.exif_transpose(image).convert("RGBA")
            backing = Image.new("RGBA", small.size, "white")
            flat = Image.alpha_composite(backing, small).convert("RGB")
            photo.colours = flat.resize((8, 8), Image.Resampling.BOX).tobytes()
            grey = flat.convert("L").resize((17, 16), Image.Resampling.BOX)
        if photo.phone_id:
            source.seek(0)
            with Image.open(source) as image:
                small = io.BytesIO()
                make_preview(image).save(small, "WEBP")
                photo.preview = small.getvalue()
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
    converted_name = not photo.path.lower().endswith((".heic", ".heif"))  # a JPG of the same size is usually made from it
    return (-photo.width * photo.height, converted_name, copy_name, camera_name, photo.mtime, photo.path.lower())


def find_groups(folders, lookalikes=True, progress=lambda text, done, total: None, cancelled=lambda: False):
    """Return groups of two or more photos, best one first."""
    def run(work, items, text):
        with ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as pool:
            for done, _ in enumerate(pool.map(work, items), 1):
                if cancelled():
                    pool.shutdown(cancel_futures=True)
                    raise Cancelled
                progress(text, done, len(items))

    def listing(found):
        if cancelled():
            raise Cancelled
        progress(f"Listing images, {found:,} found", 0, 0)

    listing(0)
    photos = list_photos(folders, listing)
    by_size = defaultdict(list)
    for photo in photos:
        by_size[photo.size].append(photo)

    def digest(photo):
        try:
            if not photo.phone_id:
                photo.digest = hash_file(photo.path)
                return
            data = read_phone(photo)
            if not photo.converted:  # a converted copy can't prove the originals are the same
                photo.digest = hashlib.sha256(data).hexdigest()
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
            photo.preview, photo.taken, photo.colours = same[0].preview, same[0].taken, same[0].colours

    if lookalikes:
        # Compare with the first picture of each group only, so a chain of small changes can't join different photos.
        # shortcut: compares every pair, fine to about 20,000 images; use a BK-tree beyond that.
        merged, shots = [], defaultdict(list)
        sets.sort(key=lambda same: keep_order(same[0]))
        for done, same in enumerate(sets, 1):
            if cancelled():
                raise Cancelled
            mark = same[0].fingerprint
            # The same shot first, or a burst photo that looks alike could claim it.
            home = next((g for photo, g in shots[same[0].taken] if same_photo(photo, same[0])), None)
            if home is None and mark is not None:
                home = next((g for m, g in merged if m is not None and (m ^ mark).bit_count() <= LOOKALIKE_LIMIT), None)
            if home is None:
                home = list(same)
                merged.append((mark, home))
            else:
                home.extend(same)
            if same[0].taken:
                shots[same[0].taken].append((same[0], home))
            if done % 200 == 0:
                progress("Matching lookalikes", done, len(sets))
        sets = [group for _, group in merged]
    groups = [sorted(group, key=keep_order) for group in sets if len(group) > 1]
    return sorted(groups, key=lambda group: (not is_exact(group), group[0].path.lower()))


def is_exact(group):
    return bool(group[0].digest) and all(p.digest == group[0].digest for p in group)


def same_photo(a, b):
    """An exact copy, or the same shot saved in another format. Edits, crops and burst shots don't count."""
    if a.digest and a.digest == b.digest:
        return True
    if not a.taken or a.taken != b.taken:
        return False
    return same_look(a, b)


def same_look(a, b):
    """The same shape and colours, so not cropped, turned or edited."""
    if not a.colours or not b.colours or abs(a.width * b.height - b.width * a.height) > 0.01 * a.width * b.height:
        return False
    return max(abs(x - y) for x, y in zip(a.colours, b.colours)) <= COLOUR_LIMIT


def extra_copies(group):
    """Every photo that is the same as one being kept. Photos that can't be removed are kept first."""
    kept, extra = [p for p in group if p.converted], []
    for photo in group:
        if not photo.converted:
            (extra if any(same_photo(photo, k) for k in kept) else kept).append(photo)
    return extra


def smaller_copies(group):
    """Lower quality versions of the best one, like those messaging apps save. A burst shot could slip in."""
    best = group[0]
    return [p for p in group if not p.converted and p.width * p.height < best.width * best.height and same_look(best, p)]


def all_but_best(group):
    return [p for p in group[1:] if not p.converted]


def unchanged(photo):
    if photo.phone_id:
        return True  # too slow to check here; move_off_phone reads it again before deleting anything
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
    return [p for p in chosen if unchanged(p) and not p.converted]


def still_there(photo):
    """Read a photo that is being kept, to be sure it really is still there."""
    if not photo.phone_id:
        return unchanged(photo)
    try:
        data = phone.read(photo.phone_id)
    except OSError:
        return False
    return bool(data) and (not photo.digest or hashlib.sha256(data).hexdigest() == photo.digest)


def move_off_phone(photo, keepers, folder):
    """Save a photo to the PC, check it, then delete it from the phone. True if it's gone from the phone."""
    if not any(still_there(p) for p in keepers):
        return False
    try:
        data = phone.read(photo.phone_id)
        if len(data) != photo.size or (photo.digest and hashlib.sha256(data).hexdigest() != photo.digest):
            return False
        phone.save(data, os.path.basename(photo.path), photo.mtime, folder)
    except OSError:
        return False
    return phone.delete(photo.phone_id)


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

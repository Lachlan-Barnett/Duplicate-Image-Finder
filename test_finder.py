"""Run: py test_finder.py"""
import io
import os
import random
import shutil
import tempfile

from PIL import Image

import finder


def picture(seed):
    rng = random.Random(seed)
    return Image.frombytes("RGB", (12, 9), rng.randbytes(12 * 9 * 3)).resize((800, 600), Image.Resampling.BICUBIC)


with tempfile.TemporaryDirectory() as folder:
    at = lambda name: os.path.join(folder, name)
    picture(1).save(at("Beach.jpg"), quality=95)
    shutil.copy2(at("Beach.jpg"), at("IMG_0001.jpg"))
    picture(1).resize((400, 300)).save(at("small.png"))
    turned = Image.Exif()
    turned[274] = 6
    picture(1).rotate(90, expand=True).save(at("sideways.jpg"), exif=turned)
    picture(2).save(at("other.jpg"))
    Image.new("RGB", (300, 300), "white").save(at("white.png"))
    Image.new("RGB", (200, 200), "black").save(at("black.png"))
    for name in ("broken1.jpg", "broken2.jpg"):
        open(at(name), "wb").write(b"not an image")
    names = lambda group: [os.path.basename(p.path) for p in group]

    exact = finder.find_groups([folder, folder], lookalikes=False)
    assert sorted(map(names, exact)) == [["Beach.jpg", "IMG_0001.jpg"], ["broken1.jpg", "broken2.jpg"]], list(map(names, exact))

    groups = finder.find_groups([folder])
    beach = next(g for g in groups if "Beach.jpg" in names(g))
    assert set(names(beach)) == {"Beach.jpg", "IMG_0001.jpg", "small.png", "sideways.jpg"}, names(beach)
    assert len(groups) == 2 and not finder.is_exact(beach)
    assert names(finder.extra_copies(beach)) == ["IMG_0001.jpg"]  # resized and turned copies are never picked for you

    everything = {p.path for p in beach}
    assert finder.safe_to_remove(beach, everything) == []  # one must always stay
    copy = at("IMG_0001.jpg")
    assert names(finder.safe_to_remove(beach, {copy})) == ["IMG_0001.jpg"]
    open(copy, "ab").write(b"changed")
    assert finder.safe_to_remove(beach, {copy}) == []  # changed since the scan

    assert finder.recycle([copy, at("small.png")]) == [] and os.path.exists(at("Beach.jpg"))
    assert finder.recycle([]) == []

# The same shot in another format is ticked, but not an edit, a burst shot or a photo without the exact time.
def shot(name, time="1", image=None, converted=False):
    exif = Image.Exif()
    exif[272] = "Camera"
    if time:
        exif.get_ifd(0x8769).update({36867: "2026:01:01 10:00:00", 37521: time})
    path = os.path.join(shots, name)
    (image or picture(9)).save(path, exif=exif)
    photo = finder.Photo(path, 1, 0, converted=converted)
    finder.read_fingerprint(photo)
    return photo


with tempfile.TemporaryDirectory() as shots:
    red = Image.merge("RGB", [c.point(lambda v, add=add: min(255, v + add)) for c, add in zip(picture(9).split(), (40, 0, 0))])
    heic, jpg = shot("a.heic"), shot("b.jpg")
    others = [shot("edit.jpg", image=red), shot("crop.jpg", image=picture(9).crop((0, 0, 800, 400))), shot("burst.jpg", "2"), shot("unknown.jpg", None)]
    assert finder.extra_copies(sorted([jpg, heic, *others], key=finder.keep_order)) == [jpg]
    small = shot("small.jpg", None, picture(9).resize((400, 300)))
    small_red = shot("small red.jpg", None, red.resize((400, 300)))
    assert finder.smaller_copies([heic, jpg, *others, small, small_red]) == [small]
    stuck = shot("stuck.jpg", converted=True)
    assert finder.all_but_best([heic, stuck, jpg, small_red]) == [jpg, small_red]
    assert finder.extra_copies([heic, jpg, stuck]) == [heic, jpg]  # one that can't be removed doesn't block the rest
    assert finder.extra_copies([stuck, shot("stuck2.jpg", converted=True)]) == []

# A pretend phone: id -> (size it reports, bytes it sends)
def jpeg(seed):
    data = io.BytesIO()
    picture(seed).save(data, "JPEG")
    return data.getvalue()


one, two = jpeg(5), jpeg(6)
store = {"a": (len(one), one), "b": (len(one), one), "heic": (len(two) * 3, two), "heic copy": (len(two) * 3, two)}
name = finder.phone.PREFIX + "Test"


def fake_read(ids):
    if ids[0] not in store:
        raise OSError
    return store[ids[0]][1]


finder.phone.files = lambda *_: [(f"{name}\\{k}.jpg", [k], size, 0) for k, (size, _) in store.items()]
finder.phone.read = fake_read
finder.phone.delete = lambda ids: bool(store.pop(ids[0]))
groups = finder.find_groups([name])
same = next(g for g in groups if finder.is_exact(g))
converted = next(g for g in groups if g is not same)
assert len(groups) == 2 and len(same) == len(converted) == 2 and same[0].preview
assert not finder.extra_copies(converted) and finder.safe_to_remove(converted, {converted[0].path}) == []
with tempfile.TemporaryDirectory() as folder:
    keep, extra = same
    assert not finder.move_off_phone(converted[0], converted[1:], folder) and not os.listdir(folder)
    original = store[extra.phone_id[0]]
    store[extra.phone_id[0]] = (original[0], original[1][:-9])  # cut off halfway
    assert not finder.move_off_phone(extra, [keep], folder) and extra.phone_id[0] in store
    store[extra.phone_id[0]] = original
    kept = store.pop(keep.phone_id[0])
    assert not finder.move_off_phone(extra, [keep], folder) and extra.phone_id[0] in store  # nothing left to keep
    store[keep.phone_id[0]] = kept
    assert finder.move_off_phone(extra, [keep], folder) and extra.phone_id[0] not in store
    assert open(os.path.join(folder, os.listdir(folder)[0]), "rb").read() == one
    finder.phone.save(b"x", os.listdir(folder)[0], 0, folder)
    assert len(os.listdir(folder)) == 2  # never overwrites
print("All checks passed")

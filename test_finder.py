"""Run: py test_finder.py"""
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
    assert names(finder.extra_copies(beach)) == ["IMG_0001.jpg"]  # lookalikes are never picked for you

    everything = {p.path for p in beach}
    assert finder.safe_to_remove(beach, everything) == []  # one must always stay
    copy = at("IMG_0001.jpg")
    assert names(finder.safe_to_remove(beach, {copy})) == ["IMG_0001.jpg"]
    open(copy, "ab").write(b"changed")
    assert finder.safe_to_remove(beach, {copy}) == []  # changed since the scan

    assert finder.recycle([copy, at("small.png")]) == [] and os.path.exists(at("Beach.jpg"))
    assert finder.recycle([]) == []
print("All checks passed")

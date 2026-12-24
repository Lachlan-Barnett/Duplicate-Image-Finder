# Duplicate Image Finder

A Windows app that finds copies of the same photo, shows them side by side and moves the ones you pick to the Recycle Bin.

- **Exact copies:** files with the same contents, whatever they're called.
- **Lookalikes:** the same picture resized, re-saved or in another format. Burst shots can match too, so check them before removing any.
- **Suggested keep:** the biggest picture, then a real name over `IMG_1234` or `photo (1)`.
- Nothing is uploaded, and nothing is removed until you confirm.

## Run it

Needs Windows and Python 3.11 or later.

```
pip install -r requirements.txt
py duplicate_image_finder.py
```

1. **Add folder** as many times as you like, then **Scan**.
2. Pick a group on the left. Double-click a photo to open it.
3. Tick **Remove** on the ones you don't want, or use **Tick all extra exact copies**. Lookalikes are never ticked for you.
4. **Move ticked to Recycle Bin**.

## Safety

- One photo in every group always stays. If you tick them all, that group is skipped.
- Files that changed since the scan are skipped.
- If a drive has no Recycle Bin, such as a USB stick, Windows asks before deleting for good.

## Limits

- OneDrive photos that aren't downloaded are skipped.
- HEIC photos only match as exact copies.
- Cropped or heavily edited photos usually won't match.
- Videos aren't checked.

## Test

```
py test_finder.py
```

## Build the exe

The exe isn't in the repo. Run this again after changing the code (needs `pip install pyinstaller`):

```
py -m PyInstaller --onefile --windowed --name "Duplicate Image Finder" --distpath . duplicate_image_finder.py
```

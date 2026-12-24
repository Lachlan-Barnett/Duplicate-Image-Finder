# Duplicate Image Finder

A Windows app that finds copies of the same photo, shows them side by side and removes the ones you pick. Works on folders, drives and phones.

- **Exact copies:** files with the same contents, whatever they're called.
- **Lookalikes:** the same picture resized, re-saved or in another format. Burst shots can match too, so check them before removing any.
- **Suggested keep:** the biggest picture, then HEIC over JPG, then a real name over `IMG_1234` or `photo (1)`.
- Nothing is uploaded, and nothing is removed until you confirm.

## Run it

Needs Windows and Python 3.11 or later.

```
pip install -r requirements.txt
py duplicate_image_finder.py
```

1. **Add folder** as many times as you like, or **Add phone**, then **Scan**. Add both to compare a phone with the PC.
2. Pick a group on the left. Double-click a photo to open it.
3. Tick **Remove** on the ones you don't want, or use **Tick all extra copies**. It ticks exact copies, and the same shot saved in another format (same camera, same split second, same colours).
   **Tick smaller copies** ticks lower quality versions, like those messaging apps save. Look through these first, because a burst shot can slip in.
   **Tick all but suggested** ticks everything in the list except each **Suggested keep**. That includes edited versions and different shots, so check the list first.
   Click a column header to sort the list, and again to reverse it.
4. **Remove ticked**.

## Phones

Plug the phone in by USB and unlock it. On Android, choose **File transfer**. On an iPhone, tap **Trust**. Nothing is installed on the phone.

- It checks every folder except `Android` (app data) and hidden ones.
- With lookalikes on, it has to read every photo, so 2,000 photos take about 15 minutes. Turn lookalikes off for a quicker scan.
- Phones have no Recycle Bin. Each photo is saved to a folder you pick and checked, then deleted from the phone for good.
- Phones that store photos as HEIC may send Windows a converted JPG. Those can be compared but not removed, because the PC never gets the original.

## Safety

- One photo in every group always stays. If you tick them all, that group is skipped.
- Files that changed since the scan are skipped.
- A phone photo is only deleted after a complete copy is saved and another photo in its group is confirmed to still be there.
- If a drive has no Recycle Bin, such as a USB stick, Windows asks before deleting for good.

## Limits

- OneDrive photos that aren't downloaded are skipped.
- Cropped or heavily edited photos usually won't match.
- Videos aren't checked.

## Test

```
py test_finder.py
```

## Build the exe

The exe isn't in the repo. Run this again after changing the code (needs `pip install pyinstaller`):

```
py -m PyInstaller --onefile --windowed --icon icon.ico --name "Duplicate Image Finder" --distpath . duplicate_image_finder.py
```

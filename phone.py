"""Reads photos from a phone plugged in by USB, through Windows' own phone support. Needs no app or setup on the phone."""
import hashlib
import os
import threading

import pythoncom
import pywintypes
import win32timezone  # noqa: F401  pywin32 loads this itself for dates, so the exe build misses it unless it is named here
from win32com.shell import shell, shellcon

PREFIX = "Phone: "
SKIP_FOLDERS = {"android"}  # app data, mostly thumbnails and caches
SHELL_PROPERTIES = pywintypes.IID("{B725F130-47EF-101A-A5F1-02608C9EEBAC}")
SIZE, MODIFIED = (SHELL_PROPERTIES, 12), (SHELL_PROPERTIES, 14)
FILE_NAME = (pywintypes.IID("{41CF5AE0-F75A-4806-BD87-59C7D9248EB9}"), 100)
SILENT = 0x0004 | 0x0010 | 0x0400  # no progress window, no questions, no error pop-ups
one_at_a_time = threading.Lock()  # a phone only serves one request at a time


def _children(folder):
    listing = folder.EnumObjects(0, shellcon.SHCONTF_FOLDERS | shellcon.SHCONTF_NONFOLDERS)
    while listing and (found := listing.Next(20)):
        yield from found


def _open(ids):
    return shell.SHGetDesktopFolder().BindToObject(ids, None, shell.IID_IShellFolder2)


def _devices():
    pythoncom.CoInitialize()
    computer = shell.SHGetSpecialFolderLocation(0, shellcon.CSIDL_DRIVES)
    folder = _open(computer)
    for child in _children(folder):
        if "\\\\?\\" in folder.GetDisplayNameOf(child, shellcon.SHGDN_FORPARSING):  # a USB device without a drive letter
            yield PREFIX + folder.GetDisplayNameOf(child, 0), computer + child


def names():
    return [name for name, _ in _devices()]


def files(name, extensions, tick=lambda: None):
    """Yield (path to show, id, size, modified time in ns) for each file with one of these extensions."""
    ids = dict(_devices()).get(name)
    if ids is None:
        raise OSError(f"{name} isn't connected, or is locked")
    waiting = [(name, ids)]
    while waiting:
        path, ids = waiting.pop()
        folder = _open(ids)
        for child in _children(folder):
            tick()
            if folder.GetAttributesOf([child], shellcon.SFGAO_FOLDER) & shellcon.SFGAO_FOLDER:
                label = folder.GetDisplayNameOf(child, 0)
                if label.lower() not in SKIP_FOLDERS and not label.startswith("."):
                    waiting.append((f"{path}\\{label}", ids + child))
                continue
            label = str(folder.GetDetailsEx(child, FILE_NAME))
            size = int(folder.GetDetailsEx(child, SIZE) or 0)
            if size and os.path.splitext(label)[1].lower() in extensions:
                modified = folder.GetDetailsEx(child, MODIFIED)
                yield f"{path}\\{label}", ids + child, size, int(modified.timestamp() * 1e9) if modified else 0


def read(ids):
    pythoncom.CoInitialize()
    with one_at_a_time:
        try:
            stream = _open(ids[:-1]).BindToStorage(ids[-1:], None, pythoncom.IID_IStream)
            data = bytearray()
            while part := stream.Read(1 << 20):
                data += part
        except pywintypes.com_error as error:
            raise OSError("The phone didn't send this file") from error
    return bytes(data)


def delete(ids):
    """Delete one file from the phone for good. True only if it can't be read any more."""
    pythoncom.CoInitialize()
    try:
        job = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None, pythoncom.CLSCTX_ALL, shell.IID_IFileOperation)
        job.SetOperationFlags(SILENT)
        job.DeleteItem(shell.SHCreateItemFromIDList(ids, shell.IID_IShellItem), None)
        job.PerformOperations()
        if job.GetAnyOperationsAborted():
            return False
    except pywintypes.com_error:
        return False
    try:
        read(ids)
    except OSError:
        return True
    return False


def save(data, name, modified, folder):
    """Write a file under a name that isn't taken, then read it back to check it."""
    os.makedirs(folder, exist_ok=True)
    base, extension = os.path.splitext(name)
    number = 0
    while True:
        path = os.path.join(folder, f"{base} ({number}){extension}" if number else name)
        try:
            with open(path, "xb") as file:
                file.write(data)
            break
        except FileExistsError:
            number += 1
    with open(path, "rb") as file:
        if hashlib.sha256(file.read()).digest() != hashlib.sha256(data).digest():
            raise OSError("The saved copy doesn't match")
    if modified:
        os.utime(path, ns=(modified, modified))
    return path

"""Encrypt small secrets for the current Windows user (DPAPI).

Only this Windows account on this PC can decrypt them, so a copied data
folder does not leak the Steam sign-in.
"""
from __future__ import annotations

import base64
import ctypes
import sys


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _call(fn, data: bytes) -> bytes:
    buf = ctypes.create_string_buffer(data, len(data))
    src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):  # CRYPTPROTECT_UI_FORBIDDEN
        raise OSError("Windows 無法加解密登入資料")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def protect(text: str) -> str:
    if sys.platform != "win32":
        raise OSError("只有 Windows 支援安全保存登入資料")
    return base64.b64encode(_call(ctypes.windll.crypt32.CryptProtectData, text.encode("utf-8"))).decode("ascii")


def unprotect(blob: str) -> str:
    if sys.platform != "win32":
        raise OSError("只有 Windows 支援安全保存登入資料")
    return _call(ctypes.windll.crypt32.CryptUnprotectData, base64.b64decode(blob)).decode("utf-8")

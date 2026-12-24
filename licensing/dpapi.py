# -*- coding: utf-8 -*-
"""Windows DPAPI helpers for install binding (no-op elsewhere)."""
from __future__ import annotations

import base64
import sys


def protect(plain: bytes) -> bytes:
    if sys.platform != "win32":
        return plain
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32

        def _blob_from_bytes(data: bytes) -> DATA_BLOB:
            buf = ctypes.create_string_buffer(data)
            blob = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
            return blob, buf

        in_blob, _ = _blob_from_bytes(plain)
        out_blob = DATA_BLOB()
        if not crypt32.CryptProtectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
            return plain
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return plain


def unprotect(data: bytes) -> bytes:
    if sys.platform != "win32":
        return data
    try:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32

        def _blob_from_bytes(raw: bytes) -> DATA_BLOB:
            buf = ctypes.create_string_buffer(raw)
            return DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))), buf

        in_blob, _ = _blob_from_bytes(data)
        out_blob = DATA_BLOB()
        if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
            return data
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)
    except Exception:
        return data


def encode_protected(plain: bytes) -> str:
    return base64.urlsafe_b64encode(protect(plain)).decode("ascii")


def decode_protected(text: str) -> bytes:
    return unprotect(base64.urlsafe_b64decode(text.encode("ascii")))
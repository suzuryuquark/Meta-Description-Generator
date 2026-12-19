import base64
import binascii
import ctypes
import sys
from ctypes import wintypes


class SecretProtectionError(Exception):
    """Safe secret-protection error that never contains secret material."""


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


class WindowsDpapiProtector:
    """Protect secrets for the current Windows user with DPAPI."""

    _CRYPTPROTECT_UI_FORBIDDEN = 0x1
    _ENTROPY = b"AI Meta Description Generator|gemini-api-key|v1"

    @staticmethod
    def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array[ctypes.c_char]]:
        buffer = ctypes.create_string_buffer(data, max(1, len(data)))
        blob = _DataBlob(
            len(data),
            ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)),
        )
        return blob, buffer

    @staticmethod
    def _zero(buffer: ctypes.Array[ctypes.c_char]) -> None:
        ctypes.memset(ctypes.addressof(buffer), 0, ctypes.sizeof(buffer))

    @staticmethod
    def _windows_functions():
        if sys.platform != "win32":
            raise SecretProtectionError("この環境ではWindowsの秘密保護機能を利用できません")

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            wintypes.LPCWSTR,
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        return crypt32, kernel32

    def protect(self, plaintext: str) -> str:
        if not isinstance(plaintext, str) or not plaintext:
            raise SecretProtectionError("空のAPIキーは保護できません")

        crypt32, kernel32 = self._windows_functions()
        plaintext_blob, plaintext_buffer = self._blob(plaintext.encode("utf-8"))
        entropy_blob, entropy_buffer = self._blob(self._ENTROPY)
        output_blob = _DataBlob()
        try:
            succeeded = crypt32.CryptProtectData(
                ctypes.byref(plaintext_blob),
                "AI Meta Description Generator API key",
                ctypes.byref(entropy_blob),
                None,
                None,
                self._CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(output_blob),
            )
            if not succeeded:
                raise SecretProtectionError("APIキーをWindowsで暗号化できませんでした")
            ciphertext = ctypes.string_at(output_blob.pbData, output_blob.cbData)
            return base64.b64encode(ciphertext).decode("ascii")
        finally:
            self._zero(plaintext_buffer)
            self._zero(entropy_buffer)
            if output_blob.pbData:
                ctypes.memset(output_blob.pbData, 0, output_blob.cbData)
                kernel32.LocalFree(output_blob.pbData)

    def unprotect(self, ciphertext: str) -> str:
        if not isinstance(ciphertext, str) or not ciphertext:
            raise SecretProtectionError("保存済みAPIキーの形式が正しくありません")
        try:
            encrypted = base64.b64decode(ciphertext, validate=True)
        except (ValueError, binascii.Error):
            raise SecretProtectionError("保存済みAPIキーの形式が正しくありません") from None
        if not encrypted:
            raise SecretProtectionError("保存済みAPIキーの形式が正しくありません")

        crypt32, kernel32 = self._windows_functions()
        ciphertext_blob, ciphertext_buffer = self._blob(encrypted)
        entropy_blob, entropy_buffer = self._blob(self._ENTROPY)
        output_blob = _DataBlob()
        try:
            succeeded = crypt32.CryptUnprotectData(
                ctypes.byref(ciphertext_blob),
                None,
                ctypes.byref(entropy_blob),
                None,
                None,
                self._CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(output_blob),
            )
            if not succeeded:
                raise SecretProtectionError("保存済みAPIキーをこのWindowsユーザーで復号できません")
            plaintext = ctypes.string_at(output_blob.pbData, output_blob.cbData)
            try:
                return plaintext.decode("utf-8")
            except UnicodeDecodeError:
                raise SecretProtectionError("保存済みAPIキーの形式が正しくありません") from None
        finally:
            self._zero(ciphertext_buffer)
            self._zero(entropy_buffer)
            if output_blob.pbData:
                ctypes.memset(output_blob.pbData, 0, output_blob.cbData)
                kernel32.LocalFree(output_blob.pbData)

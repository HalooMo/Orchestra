"""Secret vault: Windows Credential Manager (default) or file (tests/dev)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional, Protocol

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VAULT_DIR = ORCHESTRA_ROOT / "data" / "vault"
CRED_TARGET_PREFIX = "Orchestra/connectors/"


class Vault(Protocol):
    def put(self, ref: str, value: str) -> None: ...

    def get(self, ref: str) -> Optional[str]: ...

    def delete(self, ref: str) -> None: ...


def connector_secret_ref(connector_id: str) -> str:
    return f"{CRED_TARGET_PREFIX}{connector_id}"


class FileVault:
    """Plain files under data/vault/ — for tests and [orchestra].vault = file."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else DEFAULT_VAULT_DIR
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, ref: str) -> Path:
        # Safe filename from ref (slashes → __)
        safe = ref.replace("\\", "/").replace("/", "__")
        if not safe or ".." in safe:
            raise ValueError(f"Invalid vault ref: {ref!r}")
        return self.root / safe

    def put(self, ref: str, value: str) -> None:
        if not isinstance(value, str) or not value:
            raise ValueError("secret value must be a non-empty string")
        path = self._path(ref)
        path.write_text(value, encoding="utf-8")

    def get(self, ref: str) -> Optional[str]:
        path = self._path(ref)
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8")

    def delete(self, ref: str) -> None:
        path = self._path(ref)
        if path.is_file():
            path.unlink()


class CredentialManagerVault:
    """Windows Credential Manager (CRED_TYPE_GENERIC)."""

    def put(self, ref: str, value: str) -> None:
        if not isinstance(value, str) or not value:
            raise ValueError("secret value must be a non-empty string")
        _win_cred_write(ref, value)

    def get(self, ref: str) -> Optional[str]:
        return _win_cred_read(ref)

    def delete(self, ref: str) -> None:
        _win_cred_delete(ref)


def _win_cred_write(target: str, secret: str) -> None:
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    CredWriteW = advapi32.CredWriteW
    CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wintypes.DWORD]
    CredWriteW.restype = wintypes.BOOL

    blob = secret.encode("utf-16-le")
    blob_buf = ctypes.create_string_buffer(blob)
    cred = CREDENTIAL()
    cred.Flags = 0
    cred.Type = 1  # CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(blob_buf, ctypes.POINTER(ctypes.c_char))
    # CRED_PERSIST_LOCAL_MACHINE = 2
    cred.Persist = 2
    cred.UserName = "Orchestra"
    if not CredWriteW(ctypes.byref(cred), 0):
        err = ctypes.get_last_error()
        raise OSError(err, f"CredWriteW failed for {target!r}")


def _win_cred_read(target: str) -> Optional[str]:
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    CredReadW = advapi32.CredReadW
    CredFree = advapi32.CredFree

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_char)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(CREDENTIAL)),
    ]
    CredReadW.restype = wintypes.BOOL
    CredFree.argtypes = [ctypes.c_void_p]

    ptr = ctypes.POINTER(CREDENTIAL)()
    if not CredReadW(target, 1, 0, ctypes.byref(ptr)):
        err = ctypes.get_last_error()
        if err in (1168, 0x490):  # ERROR_NOT_FOUND
            return None
        raise OSError(err, f"CredReadW failed for {target!r}")
    try:
        size = ptr.contents.CredentialBlobSize
        raw = ctypes.string_at(ptr.contents.CredentialBlob, size)
        return raw.decode("utf-16-le")
    finally:
        CredFree(ptr)


def _win_cred_delete(target: str) -> None:
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    CredDeleteW = advapi32.CredDeleteW
    CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    CredDeleteW.restype = wintypes.BOOL
    if not CredDeleteW(target, 1, 0):
        err = ctypes.get_last_error()
        if err in (1168, 0x490):
            return
        raise OSError(err, f"CredDeleteW failed for {target!r}")


def build_vault(
    *,
    kind: Optional[str] = None,
    file_root: Optional[Path] = None,
) -> Vault:
    """Default from [orchestra].vault in config.toml, else platform default."""
    raw = (kind or "").strip().lower()
    if not raw:
        try:
            from admin.settings import load_main_settings

            raw = (load_main_settings().vault or "").strip().lower()
        except Exception:  # noqa: BLE001
            raw = ""
    if not raw:
        raw = "credential_manager" if sys.platform == "win32" else "file"
    if raw in {"file", "filesystem"}:
        return FileVault(file_root)
    if raw in {"credential_manager", "cred", "windows", "dpapi"}:
        if sys.platform != "win32":
            raise ValueError(
                "[orchestra].vault = \"credential_manager\" is only supported on "
                "Windows; use vault = \"file\" in config.toml"
            )
        return CredentialManagerVault()
    raise ValueError(
        f"Unknown [orchestra].vault={raw!r}. Use 'file' or 'credential_manager'."
    )

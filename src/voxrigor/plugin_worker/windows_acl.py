"""Fail-closed NTFS ACL management for Windows AppContainer worker staging.

Only read/execute access is exposed here. Writable output and storage quotas
need a separate broker and are intentionally not implemented by this module.
"""

from __future__ import annotations

import ctypes
import os
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

from voxrigor.plugin_worker.windows_appcontainer import WindowsAppContainerProfile

_ERROR_INSUFFICIENT_BUFFER = 122
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_ACL_SIZE_INFORMATION = 2
_ACCESS_ALLOWED_ACE_TYPE = 0
_TRUSTEE_IS_SID = 0
_TRUSTEE_IS_UNKNOWN = 0
_SET_ACCESS = 2
_NO_MULTIPLE_TRUSTEE = 0
_OBJECT_INHERIT_ACE = 0x01
_CONTAINER_INHERIT_ACE = 0x02
_DACL_PROTECTED = 0x1000
_FILE_ALL_ACCESS = 0x001F01FF
_FILE_GENERIC_READ = 0x00120089
_FILE_GENERIC_EXECUTE = 0x001200A0
_APPCONTAINER_READ_EXECUTE = _FILE_GENERIC_READ | _FILE_GENERIC_EXECUTE
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_SYSTEM_SID = "S-1-5-18"


class WindowsAppContainerAclError(RuntimeError):
    """Raised when a Windows AppContainer filesystem ACL cannot be verified."""


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", ctypes.c_uint32)]


class _TokenUser(ctypes.Structure):
    _fields_ = [("User", _SidAndAttributes)]


class _TrusteeW(ctypes.Structure):
    _fields_ = [
        ("pMultipleTrustee", ctypes.c_void_p),
        ("MultipleTrusteeOperation", ctypes.c_int),
        ("TrusteeForm", ctypes.c_int),
        ("TrusteeType", ctypes.c_int),
        ("ptstrName", ctypes.c_void_p),
    ]


class _ExplicitAccessW(ctypes.Structure):
    _fields_ = [
        ("grfAccessPermissions", ctypes.c_uint32),
        ("grfAccessMode", ctypes.c_int),
        ("grfInheritance", ctypes.c_uint32),
        ("Trustee", _TrusteeW),
    ]


class _AclSizeInformation(ctypes.Structure):
    _fields_ = [
        ("AceCount", ctypes.c_uint32),
        ("AclBytesInUse", ctypes.c_uint32),
        ("AclBytesFree", ctypes.c_uint32),
    ]


class _AceHeader(ctypes.Structure):
    _fields_ = [
        ("AceType", ctypes.c_ubyte),
        ("AceFlags", ctypes.c_ubyte),
        ("AceSize", ctypes.c_uint16),
    ]


class _AccessAllowedAce(ctypes.Structure):
    _fields_ = [
        ("Header", _AceHeader),
        ("Mask", ctypes.c_uint32),
        ("SidStart", ctypes.c_uint32),
    ]


def _win32_error(operation: str, error_code: int | None = None) -> WindowsAppContainerAclError:
    if error_code is None:
        get_last_error = cast(Any, getattr(ctypes, "get_last_error", lambda: 0))
        error_code = int(get_last_error())
    return WindowsAppContainerAclError(f"{operation} failed (Win32 error {error_code})")


def _is_reparse_point(path: Path) -> bool:
    """Inspect the path itself without following a symlink or junction."""

    try:
        metadata = path.lstat()
    except OSError as exc:
        raise WindowsAppContainerAclError(
            f"Could not inspect staging path ({type(exc).__name__})"
        ) from exc
    attributes = int(getattr(metadata, "st_file_attributes", 0))
    return stat.S_ISLNK(metadata.st_mode) or bool(
        attributes & _FILE_ATTRIBUTE_REPARSE_POINT
    )


def _iter_regular_tree(root: Path) -> Iterator[tuple[Path, bool]]:
    """Yield a directory tree without traversing links, junctions or special files."""

    if not isinstance(root, Path) or not root.is_absolute():
        raise ValueError("staging root must be an absolute pathlib.Path")
    if root == Path(root.anchor):
        raise ValueError("staging root must not be a filesystem volume root")
    if not root.exists() or not root.is_dir():
        raise ValueError("staging root must be an existing directory")
    if _is_reparse_point(root):
        raise WindowsAppContainerAclError("Staging roots must not be reparse points")

    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        if _is_reparse_point(current):
            raise WindowsAppContainerAclError("Staging trees must not contain reparse points")
        metadata = current.lstat()
        if stat.S_ISDIR(metadata.st_mode):
            yield current, True
            try:
                with os.scandir(current) as entries:
                    children = sorted((Path(entry.path) for entry in entries), reverse=True)
            except OSError as exc:
                raise WindowsAppContainerAclError(
                    f"Could not enumerate the staging tree ({type(exc).__name__})"
                ) from exc
            stack.extend(children)
        elif stat.S_ISREG(metadata.st_mode):
            if int(getattr(metadata, "st_nlink", 1)) != 1:
                raise WindowsAppContainerAclError(
                    "Staging trees must not contain hard-linked files"
                )
            yield current, False
        else:
            raise WindowsAppContainerAclError(
                "Staging trees may contain only regular files and directories"
            )


def _configure_acl_apis(kernel32: Any, advapi32: Any) -> None:
    """Set pointer-safe signatures for the ACL and token APIs used here."""

    signatures = (
        (kernel32, "GetCurrentProcess", [], ctypes.c_void_p),
        (
            advapi32,
            "OpenProcessToken",
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int,
        ),
        (kernel32, "CloseHandle", [ctypes.c_void_p], ctypes.c_int),
        (kernel32, "LocalFree", [ctypes.c_void_p], ctypes.c_void_p),
        (
            advapi32,
            "GetTokenInformation",
            [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
            ],
            ctypes.c_int,
        ),
        (
            advapi32,
            "ConvertStringSidToSidW",
            [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int,
        ),
        (
            advapi32,
            "EqualSid",
            [ctypes.c_void_p, ctypes.c_void_p],
            ctypes.c_int,
        ),
        (
            advapi32,
            "SetEntriesInAclW",
            [
                ctypes.c_uint32,
                ctypes.POINTER(_ExplicitAccessW),
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            ],
            ctypes.c_uint32,
        ),
        (
            advapi32,
            "SetNamedSecurityInfoW",
            [
                ctypes.c_wchar_p,
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ],
            ctypes.c_uint32,
        ),
        (
            advapi32,
            "GetNamedSecurityInfoW",
            [
                ctypes.c_wchar_p,
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_void_p),
            ],
            ctypes.c_uint32,
        ),
        (
            advapi32,
            "GetSecurityDescriptorDacl",
            [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_int),
            ],
            ctypes.c_int,
        ),
        (
            advapi32,
            "GetSecurityDescriptorControl",
            [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_uint16),
                ctypes.POINTER(ctypes.c_uint32),
            ],
            ctypes.c_int,
        ),
        (
            advapi32,
            "GetAclInformation",
            [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int],
            ctypes.c_int,
        ),
        (
            advapi32,
            "GetAce",
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            ctypes.c_int,
        ),
    )
    for library, name, arguments, result in signatures:
        function = getattr(library, name, None)
        if function is None:
            raise WindowsAppContainerAclError(f"Required Windows API {name} is unavailable")
        try:
            function.argtypes = arguments
            function.restype = result
        except (AttributeError, TypeError):
            # Test doubles and Python callables do not expose ctypes signature slots.
            continue


class WindowsAppContainerAcl:
    """Apply and verify explicit read/execute NTFS ACLs for one AppContainer SID.

    The resulting DACL contains exactly three allow entries: the current host
    user and LocalSystem retain full control for cleanup, while the AppContainer
    receives read/execute only. The DACL is protected from inherited grants.
    No writable output directory, registry access, or disk quota is provided.
    """

    def __init__(self, profile: WindowsAppContainerProfile) -> None:
        if os.name != "nt":
            raise WindowsAppContainerAclError(
                "AppContainer filesystem ACLs are available only on Windows"
            )
        if not isinstance(profile, WindowsAppContainerProfile):
            raise TypeError("profile must be a WindowsAppContainerProfile")
        self._profile = profile
        self._kernel32 = profile._kernel32
        self._advapi32 = profile._advapi32
        _configure_acl_apis(self._kernel32, self._advapi32)

    def grant_read_execute_tree(self, root: Path) -> tuple[Path, ...]:
        """Replace ACLs on every existing node in a regular staging tree."""

        nodes = tuple(_iter_regular_tree(root))
        for path, is_directory in nodes:
            inheritance = (
                _OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE if is_directory else 0
            )
            self._set_read_execute_acl(path, inheritance=inheritance)
            self.verify_read_execute_path(path)
        return tuple(path for path, _ in nodes)

    def verify_read_execute_tree(self, root: Path) -> tuple[Path, ...]:
        """Verify the expected protected DACL on every node in a staging tree."""

        nodes = tuple(_iter_regular_tree(root))
        for path, _ in nodes:
            self.verify_read_execute_path(path)
        return tuple(path for path, _ in nodes)

    def _get_current_user_sid(self) -> tuple[Any, int]:
        process = self._kernel32.GetCurrentProcess()
        if not process:
            raise _win32_error("GetCurrentProcess")
        token = ctypes.c_void_p()
        if not self._advapi32.OpenProcessToken(
            process,
            _TOKEN_QUERY,
            ctypes.byref(token),
        ):
            raise _win32_error("OpenProcessToken(current user)")
        if not token.value:
            raise WindowsAppContainerAclError("OpenProcessToken returned a null token")

        try:
            required = ctypes.c_uint32()
            succeeded = self._advapi32.GetTokenInformation(
                token,
                _TOKEN_USER,
                None,
                0,
                ctypes.byref(required),
            )
            if succeeded:
                raise WindowsAppContainerAclError(
                    "GetTokenInformation(TokenUser) size query unexpectedly succeeded"
                )
            get_last_error = cast(Any, getattr(ctypes, "get_last_error", lambda: 0))
            if int(get_last_error()) != _ERROR_INSUFFICIENT_BUFFER:
                raise _win32_error("GetTokenInformation(TokenUser size query)")
            if required.value < ctypes.sizeof(_TokenUser):
                raise WindowsAppContainerAclError("TokenUser returned an undersized buffer")
            buffer = ctypes.create_string_buffer(required.value)
            if not self._advapi32.GetTokenInformation(
                token,
                _TOKEN_USER,
                buffer,
                required.value,
                ctypes.byref(required),
            ):
                raise _win32_error("GetTokenInformation(TokenUser)")
            user_sid = ctypes.cast(buffer, ctypes.POINTER(_TokenUser)).contents.User.Sid
            if not user_sid:
                raise WindowsAppContainerAclError(
                    "The current host token contains a null user SID"
                )
            return buffer, int(user_sid)
        finally:
            if token.value and not self._kernel32.CloseHandle(token):
                raise _win32_error("CloseHandle(current process token)")

    def _convert_system_sid(self) -> int:
        sid = ctypes.c_void_p()
        if not self._advapi32.ConvertStringSidToSidW(_SYSTEM_SID, ctypes.byref(sid)):
            raise _win32_error("ConvertStringSidToSidW(LocalSystem)")
        if not sid.value:
            raise WindowsAppContainerAclError(
                "ConvertStringSidToSidW returned a null SYSTEM SID"
            )
        return int(sid.value)

    def _free_local_allocation(self, pointer: int, operation: str) -> None:
        if pointer and self._kernel32.LocalFree(ctypes.c_void_p(pointer)):
            raise _win32_error(f"LocalFree({operation})")

    def _set_read_execute_acl(self, path: Path, *, inheritance: int) -> None:
        host_buffer, host_sid = self._get_current_user_sid()
        system_sid = self._convert_system_sid()
        dacl = ctypes.c_void_p()
        try:
            if self._advapi32.EqualSid(
                ctypes.c_void_p(host_sid),
                ctypes.c_void_p(system_sid),
            ):
                raise WindowsAppContainerAclError(
                    "Running the worker host as LocalSystem is not supported"
                )
            entries_type = _ExplicitAccessW * 3
            entries = entries_type(
                self._entry(host_sid, _FILE_ALL_ACCESS, inheritance),
                self._entry(system_sid, _FILE_ALL_ACCESS, inheritance),
                self._entry(self._profile.sid, _APPCONTAINER_READ_EXECUTE, inheritance),
            )
            status = int(
                self._advapi32.SetEntriesInAclW(
                    3,
                    entries,
                    None,
                    ctypes.byref(dacl),
                )
            )
            if status != 0:
                raise _win32_error("SetEntriesInAclW", status)
            if not dacl.value:
                raise WindowsAppContainerAclError("SetEntriesInAclW returned a null DACL")

            status = int(
                self._advapi32.SetNamedSecurityInfoW(
                    str(path),
                    _SE_FILE_OBJECT,
                    _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                    None,
                    None,
                    dacl,
                    None,
                )
            )
            if status != 0:
                raise _win32_error("SetNamedSecurityInfoW", status)
        finally:
            if dacl.value:
                self._free_local_allocation(int(dacl.value), "new DACL")
            self._free_local_allocation(system_sid, "SYSTEM SID")
            # Keep the token-user buffer alive until SetEntriesInAclW copied its SID.
            _ = host_buffer

    @staticmethod
    def _entry(sid: int, access_mask: int, inheritance: int) -> _ExplicitAccessW:
        trustee = _TrusteeW(
            pMultipleTrustee=None,
            MultipleTrusteeOperation=_NO_MULTIPLE_TRUSTEE,
            TrusteeForm=_TRUSTEE_IS_SID,
            TrusteeType=_TRUSTEE_IS_UNKNOWN,
            ptstrName=ctypes.c_void_p(sid),
        )
        return _ExplicitAccessW(
            grfAccessPermissions=access_mask,
            grfAccessMode=_SET_ACCESS,
            grfInheritance=inheritance,
            Trustee=trustee,
        )

    def verify_read_execute_path(self, path: Path) -> None:
        """Fail unless the path has the expected protected three-entry DACL."""

        if not isinstance(path, Path) or not path.is_absolute() or _is_reparse_point(path):
            raise ValueError("ACL verification requires an absolute non-reparse path")
        host_buffer, host_sid = self._get_current_user_sid()
        system_sid = self._convert_system_sid()
        descriptor = ctypes.c_void_p()
        try:
            if self._advapi32.EqualSid(
                ctypes.c_void_p(host_sid),
                ctypes.c_void_p(system_sid),
            ):
                raise WindowsAppContainerAclError(
                    "Running the worker host as LocalSystem is not supported"
                )
            status = int(
                self._advapi32.GetNamedSecurityInfoW(
                    str(path),
                    _SE_FILE_OBJECT,
                    _DACL_SECURITY_INFORMATION,
                    None,
                    None,
                    None,
                    None,
                    ctypes.byref(descriptor),
                )
            )
            if status != 0:
                raise _win32_error("GetNamedSecurityInfoW", status)
            if not descriptor.value:
                raise WindowsAppContainerAclError(
                    "GetNamedSecurityInfoW returned a null security descriptor"
                )

            present = ctypes.c_int()
            defaulted = ctypes.c_int()
            dacl_pointer = ctypes.c_void_p()
            if not self._advapi32.GetSecurityDescriptorDacl(
                descriptor,
                ctypes.byref(present),
                ctypes.byref(dacl_pointer),
                ctypes.byref(defaulted),
            ):
                raise _win32_error("GetSecurityDescriptorDacl")
            if not present.value or not dacl_pointer.value:
                raise WindowsAppContainerAclError("The staging path has a null or absent DACL")

            control = ctypes.c_uint16()
            revision = ctypes.c_uint32()
            if not self._advapi32.GetSecurityDescriptorControl(
                descriptor,
                ctypes.byref(control),
                ctypes.byref(revision),
            ):
                raise _win32_error("GetSecurityDescriptorControl")
            if not control.value & _DACL_PROTECTED:
                raise WindowsAppContainerAclError(
                    "The staging DACL is not protected from inheritance"
                )

            information = _AclSizeInformation()
            if not self._advapi32.GetAclInformation(
                dacl_pointer,
                ctypes.byref(information),
                ctypes.sizeof(information),
                _ACL_SIZE_INFORMATION,
            ):
                raise _win32_error("GetAclInformation")
            if information.AceCount != 3:
                raise WindowsAppContainerAclError(
                    "The staging DACL must contain exactly the host, SYSTEM and AppContainer ACEs"
                )

            expected = {
                host_sid: _FILE_ALL_ACCESS,
                system_sid: _FILE_ALL_ACCESS,
                self._profile.sid: _APPCONTAINER_READ_EXECUTE,
            }
            seen: set[int] = set()
            expected_flags = (
                _OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE
                if path.is_dir()
                else 0
            )
            for index in range(information.AceCount):
                ace_pointer = ctypes.c_void_p()
                if not self._advapi32.GetAce(
                    dacl_pointer,
                    index,
                    ctypes.byref(ace_pointer),
                ):
                    raise _win32_error("GetAce")
                if not ace_pointer.value:
                    raise WindowsAppContainerAclError("GetAce returned a null ACE")
                header = ctypes.cast(
                    ace_pointer,
                    ctypes.POINTER(_AceHeader),
                ).contents
                if header.AceType != _ACCESS_ALLOWED_ACE_TYPE:
                    raise WindowsAppContainerAclError("The staging DACL contains a non-allow ACE")
                if header.AceSize < ctypes.sizeof(_AccessAllowedAce):
                    raise WindowsAppContainerAclError("The staging DACL contains a truncated ACE")
                if int(header.AceFlags) != expected_flags:
                    raise WindowsAppContainerAclError(
                        "A staging DACL ACE has unexpected inheritance flags"
                    )
                ace = ctypes.cast(
                    ace_pointer,
                    ctypes.POINTER(_AccessAllowedAce),
                ).contents
                sid_pointer = ctypes.c_void_p(
                    ctypes.addressof(ace) + _AccessAllowedAce.SidStart.offset
                )
                matched_sid = next(
                    (
                        expected_sid
                        for expected_sid in expected
                        if self._advapi32.EqualSid(
                            sid_pointer,
                            ctypes.c_void_p(expected_sid),
                        )
                    ),
                    None,
                )
                if matched_sid is None or matched_sid in seen:
                    raise WindowsAppContainerAclError(
                        "The staging DACL contains an unexpected or duplicate trustee"
                    )
                if int(ace.Mask) != expected[matched_sid]:
                    raise WindowsAppContainerAclError(
                        "A staging DACL trustee has broader or narrower rights than requested"
                    )
                seen.add(matched_sid)
            if seen != set(expected):
                raise WindowsAppContainerAclError("The staging DACL is missing a required trustee")
        finally:
            if descriptor.value:
                self._free_local_allocation(int(descriptor.value), "security descriptor")
            self._free_local_allocation(system_sid, "SYSTEM SID")
            _ = host_buffer

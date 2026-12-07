"""Native Windows AppContainer profile and process-creation attributes.

This module prepares an AppContainer identity and SECURITY_CAPABILITIES
startup attribute. It does not create a process, configure filesystem or
registry ACLs, broker handles, or claim to provide a complete isolation
backend. Those controls must be implemented and externally verified before
Windows plugin execution can be enabled.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import re
from collections.abc import Callable
from typing import Any, cast

_APP_CONTAINER_NAME = re.compile(r"[-_. A-Za-z0-9]+\Z", re.ASCII)
_HRESULT_S_OK = 0
_HRESULT_ALREADY_EXISTS = 0x800700B7
_ERROR_INSUFFICIENT_BUFFER = 122
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009


class WindowsAppContainerError(RuntimeError):
    """Raised when AppContainer profile or launch-attribute setup fails."""


class _SecurityCapabilities(ctypes.Structure):
    _fields_ = [
        ("AppContainerSid", ctypes.c_void_p),
        ("Capabilities", ctypes.c_void_p),
        ("CapabilityCount", ctypes.c_uint32),
        ("Reserved", ctypes.c_uint32),
    ]


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_uint32),
        ("dwY", ctypes.c_uint32),
        ("dwXSize", ctypes.c_uint32),
        ("dwYSize", ctypes.c_uint32),
        ("dwXCountChars", ctypes.c_uint32),
        ("dwYCountChars", ctypes.c_uint32),
        ("dwFillAttribute", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("wShowWindow", ctypes.c_uint16),
        ("cbReserved2", ctypes.c_uint16),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", ctypes.c_void_p),
        ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    ]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [
        ("StartupInfo", _StartupInfo),
        ("lpAttributeList", ctypes.c_void_p),
    ]


def _load_windows_apis() -> tuple[Any, Any, Any]:
    """Load and declare the Userenv, Advapi32 and Kernel32 APIs used here."""

    if os.name != "nt":
        raise WindowsAppContainerError("AppContainer APIs are available only on Windows")
    loader = cast(Callable[..., Any], getattr(ctypes, "WinDLL", None))
    if not callable(loader):
        raise WindowsAppContainerError("The Windows API loader is unavailable")

    userenv = loader("userenv", use_last_error=True)
    userenv.CreateAppContainerProfile.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_int32
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_int32
    userenv.DeleteAppContainerProfile.argtypes = [ctypes.c_wchar_p]
    userenv.DeleteAppContainerProfile.restype = ctypes.c_int32

    advapi32 = loader("advapi32", use_last_error=True)
    advapi32.FreeSid.argtypes = [ctypes.c_void_p]
    advapi32.FreeSid.restype = ctypes.c_void_p
    advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    advapi32.EqualSid.restype = ctypes.c_int

    kernel32 = loader("kernel32", use_last_error=True)
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.InitializeProcThreadAttributeList.restype = ctypes.c_int
    kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.UpdateProcThreadAttribute.restype = ctypes.c_int
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.DeleteProcThreadAttributeList.restype = None
    return userenv, advapi32, kernel32


def _hresult_value(status: int) -> int:
    return ctypes.c_uint32(status).value


def _hresult_message(operation: str, status: int) -> WindowsAppContainerError:
    return WindowsAppContainerError(f"{operation} failed (HRESULT 0x{_hresult_value(status):08X})")


def _win32_error(operation: str) -> WindowsAppContainerError:
    get_last_error = cast(Callable[[], int], getattr(ctypes, "get_last_error", lambda: 0))
    return WindowsAppContainerError(f"{operation} failed (Win32 error {get_last_error()})")


class WindowsAppContainerProfile:
    """Own a per-user AppContainer profile SID.

    Creating the profile is persistent per user. Closing this object releases
    only the SID allocation; it does not delete the profile or its data.
    Profile deletion is a separate explicit operation.
    """

    def __init__(
        self,
        name: str,
        *,
        display_name: str = "VoxRigor Plugin Worker",
        description: str = "Restricted AppContainer identity for a VoxRigor plugin worker",
    ) -> None:
        if os.name != "nt":
            raise WindowsAppContainerError("AppContainer profiles are available only on Windows")
        if not isinstance(name, str) or not _APP_CONTAINER_NAME.fullmatch(name) or len(name) > 64:
            raise ValueError(
                "AppContainer name must be 1-64 ASCII letters, digits, spaces, '.', '_' or '-'"
            )
        if not isinstance(display_name, str) or not display_name or len(display_name) > 512:
            raise ValueError("AppContainer display_name must contain 1-512 characters")
        if not isinstance(description, str) or not description or len(description) > 2048:
            raise ValueError("AppContainer description must contain 1-2048 characters")

        self._name = name
        self._userenv, self._advapi32, self._kernel32 = _load_windows_apis()
        self._sid: int | None = None
        self._active_attribute_lists = 0
        sid = ctypes.c_void_p()
        status = int(
            self._userenv.CreateAppContainerProfile(
                name,
                display_name,
                description,
                None,
                0,
                ctypes.byref(sid),
            )
        )
        status_value = _hresult_value(status)
        if status_value == _HRESULT_S_OK:
            self._profile_created = True
        elif status_value == _HRESULT_ALREADY_EXISTS:
            self._profile_created = False
            status = int(
                self._userenv.DeriveAppContainerSidFromAppContainerName(
                    name,
                    ctypes.byref(sid),
                )
            )
            if _hresult_value(status) != _HRESULT_S_OK:
                raise _hresult_message("DeriveAppContainerSidFromAppContainerName", status)
        else:
            raise _hresult_message("CreateAppContainerProfile", status)

        if not sid.value:
            if self._profile_created:
                self._userenv.DeleteAppContainerProfile(name)
            raise WindowsAppContainerError("AppContainer profile API returned a null SID")
        self._sid = int(sid.value)

    @property
    def name(self) -> str:
        """Return the persistent profile name."""

        return self._name

    @property
    def created(self) -> bool:
        """Whether this call created the profile rather than reusing an existing one."""

        return self._profile_created

    @property
    def sid(self) -> int:
        """Return the live SID pointer for native Windows API calls."""

        if self._sid is None:
            raise WindowsAppContainerError("The AppContainer SID has already been released")
        return self._sid

    def same_sid(self, other: WindowsAppContainerProfile) -> bool:
        """Compare SID contents, not pointer addresses, using the Windows SID API."""

        if not isinstance(other, WindowsAppContainerProfile):
            return False
        return bool(
            self._advapi32.EqualSid(
                ctypes.c_void_p(self.sid),
                ctypes.c_void_p(other.sid),
            )
        )

    def _acquire_sid(self) -> int:
        sid = self.sid
        self._active_attribute_lists += 1
        return sid

    def _release_sid(self) -> None:
        if self._active_attribute_lists <= 0:
            raise WindowsAppContainerError("AppContainer SID lease accounting is invalid")
        self._active_attribute_lists -= 1

    def delete_profile(self) -> None:
        """Explicitly delete this profile and its per-user app data.

        Call only after all worker processes and file handles using the profile
        have terminated, and after this object has released its SID allocation.
        """

        if self._active_attribute_lists:
            raise WindowsAppContainerError(
                "Cannot delete an AppContainer profile while launch attributes still reference it"
            )
        if self._sid is not None:
            raise WindowsAppContainerError(
                "Release the AppContainer SID before deleting its profile"
            )
        status = int(self._userenv.DeleteAppContainerProfile(self._name))
        if _hresult_value(status) != _HRESULT_S_OK:
            raise _hresult_message("DeleteAppContainerProfile", status)

    def close(self) -> None:
        """Release the SID allocation without deleting the persistent profile."""

        if self._sid is None:
            return
        if self._active_attribute_lists:
            raise WindowsAppContainerError(
                "Close launch attributes before releasing their AppContainer SID"
            )
        sid = self._sid
        freed = self._advapi32.FreeSid(ctypes.c_void_p(sid))
        if freed:
            raise _win32_error("FreeSid")
        self._sid = None

    def __enter__(self) -> WindowsAppContainerProfile:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


class WindowsAppContainerLaunchAttributes:
    """Build STARTUPINFOEX AppContainer security capabilities for CreateProcessW.

    The generated attribute grants no optional capabilities. Keep the profile
    open for the full lifetime of this attribute list. This class does not
    launch the process or restrict inherited handles; the eventual launcher
    must use an explicit handle list and a suspended process-creation sequence.
    """

    def __init__(self, profile: WindowsAppContainerProfile) -> None:
        if os.name != "nt":
            raise WindowsAppContainerError(
                "AppContainer launch attributes are available only on Windows"
            )
        self._kernel32 = profile._kernel32
        self._profile = profile
        self._sid = profile._acquire_sid()
        self._buffer: ctypes.Array[ctypes.c_char] | None = None
        self._security_capabilities: _SecurityCapabilities | None = None
        self._initialized = False
        self._closed = False
        self._startup_info = _StartupInfoEx()
        try:
            self._initialize()
        except BaseException:
            with contextlib.suppress(Exception):
                self.close()
            raise

    def _initialize(self) -> None:
        required_size = ctypes.c_size_t()
        initialized = self._kernel32.InitializeProcThreadAttributeList(
            None,
            1,
            0,
            ctypes.byref(required_size),
        )
        if not initialized:
            get_last_error = cast(Callable[[], int], getattr(ctypes, "get_last_error", lambda: 0))
            error = get_last_error()
            if error != _ERROR_INSUFFICIENT_BUFFER:
                raise _win32_error("InitializeProcThreadAttributeList(size query)")
        if required_size.value <= 0:
            raise WindowsAppContainerError(
                "InitializeProcThreadAttributeList returned an invalid buffer size"
            )

        self._buffer = ctypes.create_string_buffer(required_size.value)
        attribute_pointer = ctypes.c_void_p(ctypes.addressof(self._buffer))
        if not self._kernel32.InitializeProcThreadAttributeList(
            attribute_pointer,
            1,
            0,
            ctypes.byref(required_size),
        ):
            raise _win32_error("InitializeProcThreadAttributeList")

        self._initialized = True
        capabilities = _SecurityCapabilities(
            AppContainerSid=ctypes.c_void_p(self._sid),
            Capabilities=None,
            CapabilityCount=0,
            Reserved=0,
        )
        if not self._kernel32.UpdateProcThreadAttribute(
            attribute_pointer,
            0,
            _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
            ctypes.byref(capabilities),
            ctypes.sizeof(capabilities),
            None,
            None,
        ):
            raise _win32_error("UpdateProcThreadAttribute(SECURITY_CAPABILITIES)")

        self._security_capabilities = capabilities
        self._startup_info.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
        self._startup_info.lpAttributeList = attribute_pointer

    @property
    def attribute_list(self) -> int:
        """Return the native attribute-list pointer for STARTUPINFOEX."""

        if self._closed or not self._initialized:
            raise WindowsAppContainerError("The AppContainer launch attributes are closed")
        return int(self._startup_info.lpAttributeList or 0)

    @property
    def startup_info(self) -> _StartupInfoEx:
        """Return the initialized STARTUPINFOEX structure."""

        if self._closed or not self._initialized:
            raise WindowsAppContainerError("The AppContainer launch attributes are closed")
        return self._startup_info

    @property
    def capability_count(self) -> int:
        """Return the number of optional capabilities granted (zero by default)."""

        if self._security_capabilities is None:
            raise WindowsAppContainerError("The AppContainer launch attributes are closed")
        return int(self._security_capabilities.CapabilityCount)

    def close(self) -> None:
        """Destroy the native attribute list before releasing its backing memory."""

        if self._closed:
            return
        if self._initialized:
            self._kernel32.DeleteProcThreadAttributeList(
                ctypes.c_void_p(self._startup_info.lpAttributeList)
            )
        self._initialized = False
        self._buffer = None
        self._security_capabilities = None
        self._profile._release_sid()
        self._closed = True

    def __enter__(self) -> WindowsAppContainerLaunchAttributes:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

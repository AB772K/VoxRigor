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
from collections.abc import Callable, Sequence
from typing import Any, cast

_APP_CONTAINER_NAME = re.compile(r"[-_. A-Za-z0-9]+\Z", re.ASCII)
_HRESULT_S_OK = 0
_HRESULT_ALREADY_EXISTS = 0x800700B7
_ERROR_INSUFFICIENT_BUFFER = 122
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_HANDLE_FLAG_INHERIT = 0x00000001
_FILE_TYPE_PIPE = 0x00000003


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
    userenv.GetAppContainerFolderPath.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.GetAppContainerFolderPath.restype = ctypes.c_int32

    ole32 = loader("ole32", use_last_error=True)
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    userenv._voxrigor_co_task_mem_free = ole32.CoTaskMemFree

    advapi32 = loader("advapi32", use_last_error=True)
    advapi32.FreeSid.argtypes = [ctypes.c_void_p]
    advapi32.FreeSid.restype = ctypes.c_void_p
    advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    advapi32.EqualSid.restype = ctypes.c_int
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.ConvertSidToStringSidW.restype = ctypes.c_int
    advapi32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.LocalFree.restype = ctypes.c_void_p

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
    kernel32.GetHandleInformation.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    kernel32.GetHandleInformation.restype = ctypes.c_int
    kernel32.GetFileType.argtypes = [ctypes.c_void_p]
    kernel32.GetFileType.restype = ctypes.c_uint32
    kernel32.CreatePipe.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    kernel32.CreatePipe.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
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

    def local_data_folder(self) -> str:
        """Return the OS-resolved LOCALAPPDATA folder for this AppContainer.

        Windows supplies this folder through GetAppContainerFolderPath. The
        returned path must be used to construct the AppContainer's
        LOCALAPPDATA, TEMP and TMP environment variables; synthesizing a
        package path from the profile name or SID is not safe.
        """

        sid_string = ctypes.c_void_p()
        if not self._advapi32.ConvertSidToStringSidW(
            ctypes.c_void_p(self.sid),
            ctypes.byref(sid_string),
        ):
            raise _win32_error("ConvertSidToStringSidW(AppContainer SID)")
        if not sid_string.value:
            raise WindowsAppContainerError(
                "ConvertSidToStringSidW returned a null SID string"
            )

        folder_path = ctypes.c_void_p()
        try:
            status = int(
                self._userenv.GetAppContainerFolderPath(
                    ctypes.cast(sid_string, ctypes.c_wchar_p),
                    ctypes.byref(folder_path),
                )
            )
            if _hresult_value(status) != _HRESULT_S_OK:
                raise _hresult_message("GetAppContainerFolderPath", status)
            if not folder_path.value:
                raise WindowsAppContainerError(
                    "GetAppContainerFolderPath returned a null folder path"
                )
            return ctypes.wstring_at(folder_path.value)
        finally:
            if folder_path.value:
                self._userenv._voxrigor_co_task_mem_free(folder_path)
            if sid_string.value:
                local_free_result = self._advapi32.LocalFree(sid_string)
                if local_free_result:
                    raise _win32_error("LocalFree(AppContainer SID string)")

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

    The generated attribute grants no optional capabilities. The required
    inherited-handle allowlist accepts only unique, already-inheritable pipe
    handles and is passed as PROC_THREAD_ATTRIBUTE_HANDLE_LIST. Keep the
    profile and supplied handles alive for the full lifetime of this list.
    This class does not launch the process; the eventual launcher must use
    bInheritHandles=True and a suspended process-creation sequence.
    """

    def __init__(
        self,
        profile: WindowsAppContainerProfile,
        inherited_handles: Sequence[int],
    ) -> None:
        if os.name != "nt":
            raise WindowsAppContainerError(
                "AppContainer launch attributes are available only on Windows"
            )
        self._kernel32 = profile._kernel32
        self._profile = profile
        self._inherited_handles = self._validate_inherited_handles(inherited_handles)
        self._sid = profile._acquire_sid()
        self._buffer: ctypes.Array[ctypes.c_char] | None = None
        self._security_capabilities: _SecurityCapabilities | None = None
        self._handle_array: Any | None = None
        self._initialized = False
        self._closed = False
        self._startup_info = _StartupInfoEx()
        try:
            self._initialize()
        except BaseException:
            with contextlib.suppress(Exception):
                self.close()
            raise

    def _validate_inherited_handles(self, handles: Sequence[int]) -> tuple[int, ...]:
        if isinstance(handles, (str, bytes)) or not isinstance(handles, Sequence):
            raise TypeError("inherited_handles must be a sequence of integer pipe handles")
        if not handles:
            raise ValueError("inherited_handles must be a non-empty explicit allowlist")

        normalized: list[int] = []
        for handle in handles:
            if isinstance(handle, bool) or not isinstance(handle, int) or handle <= 0:
                raise ValueError("Each inherited handle must be a valid positive integer")
            if handle in normalized:
                raise ValueError("inherited_handles must not contain duplicate handles")
            flags = ctypes.c_uint32()
            if not self._kernel32.GetHandleInformation(
                ctypes.c_void_p(handle),
                ctypes.byref(flags),
            ):
                raise _win32_error("GetHandleInformation")
            if not flags.value & _HANDLE_FLAG_INHERIT:
                raise WindowsAppContainerError(
                    "Every allowlisted handle must already have HANDLE_FLAG_INHERIT set"
                )
            if self._kernel32.GetFileType(ctypes.c_void_p(handle)) != _FILE_TYPE_PIPE:
                raise WindowsAppContainerError(
                    "Only pipe handles may be inherited by the AppContainer worker"
                )
            normalized.append(handle)
        return tuple(normalized)

    @property
    def inherited_handles(self) -> tuple[int, ...]:
        """Return the exact validated pipe handles placed in the native allowlist."""

        if self._closed:
            raise WindowsAppContainerError("The AppContainer launch attributes are closed")
        return self._inherited_handles

    def _initialize(self) -> None:
        required_size = ctypes.c_size_t()
        attribute_count = 2
        initialized = self._kernel32.InitializeProcThreadAttributeList(
            None,
            attribute_count,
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
            attribute_count,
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
        handle_array_type = ctypes.c_void_p * len(self._inherited_handles)
        self._handle_array = handle_array_type(*self._inherited_handles)
        if not self._kernel32.UpdateProcThreadAttribute(
            attribute_pointer,
            0,
            _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
            ctypes.cast(self._handle_array, ctypes.c_void_p),
            ctypes.sizeof(self._handle_array),
            None,
            None,
        ):
            raise _win32_error("UpdateProcThreadAttribute(HANDLE_LIST)")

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
        self._handle_array = None
        self._profile._release_sid()
        self._closed = True

    def __enter__(self) -> WindowsAppContainerLaunchAttributes:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

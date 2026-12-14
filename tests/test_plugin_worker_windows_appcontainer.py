from __future__ import annotations

import ctypes
import os
import uuid
from types import SimpleNamespace

import pytest

from voxrigor.plugin_worker import windows_appcontainer
from voxrigor.plugin_worker.windows_appcontainer import (
    WindowsAppContainerError,
    WindowsAppContainerLaunchAttributes,
    WindowsAppContainerProfile,
)


def _set_pointer(pointer: object, value: int) -> None:
    ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p)).contents.value = value


class _FakeUserenv:
    def __init__(
        self,
        *,
        create_statuses: tuple[int, ...] = (0,),
        derive_status: int = 0,
        delete_status: int = 0,
        create_sid: int = 0x12345678,
        derive_sid: int = 0xABCDEF00,
    ) -> None:
        self.create_statuses = list(create_statuses)
        self.derive_status = derive_status
        self.delete_status = delete_status
        self.create_sid = create_sid
        self.derive_sid = derive_sid
        self.create_calls: list[str] = []
        self.derive_calls: list[str] = []
        self.delete_calls: list[str] = []
        self.folder_path = r"C:\Users\Test\AppData\Local\Packages\VoxRigor\AC"
        self.folder_buffer = ctypes.create_unicode_buffer(self.folder_path)
        self.folder_calls: list[str] = []
        self.freed_folder_pointers: list[int] = []
        self.folder_status = 0
        self.null_folder_path = False
        self.folder_path = r"C:\Users\Test\AppData\Local\Packages\VoxRigor\AC"
        self.folder_buffer = ctypes.create_unicode_buffer(self.folder_path)
        self.folder_calls: list[str] = []
        self.freed_folder_pointers: list[int] = []

    def CreateAppContainerProfile(
        self,
        name: str,
        _display_name: str,
        _description: str,
        _capabilities: object,
        _capability_count: int,
        sid_pointer: object,
    ) -> int:
        self.create_calls.append(name)
        status = self.create_statuses.pop(0)
        if status == 0:
            _set_pointer(sid_pointer, self.create_sid)
        return status

    def DeriveAppContainerSidFromAppContainerName(
        self,
        name: str,
        sid_pointer: object,
    ) -> int:
        self.derive_calls.append(name)
        if self.derive_status == 0:
            _set_pointer(sid_pointer, self.derive_sid)
        return self.derive_status

    def DeleteAppContainerProfile(self, name: str) -> int:
        self.delete_calls.append(name)
        return self.delete_status

    def GetAppContainerFolderPath(self, sid_string: object, folder_pointer: object) -> int:
        value = sid_string.value if isinstance(sid_string, ctypes.c_wchar_p) else sid_string
        self.folder_calls.append(str(value))
        pointer = None
        if not self.null_folder_path:
            pointer = ctypes.cast(self.folder_buffer, ctypes.c_void_p).value
        ctypes.cast(
            folder_pointer,
            ctypes.POINTER(ctypes.c_void_p),
        ).contents.value = pointer
        return self.folder_status

    def _voxrigor_co_task_mem_free(self, pointer: object) -> None:
        self.freed_folder_pointers.append(
            int(ctypes.cast(pointer, ctypes.c_void_p).value or 0)
        )

    def GetAppContainerFolderPath(self, sid_string: str, folder_pointer: object) -> int:
        self.folder_calls.append(sid_string)
        ctypes.cast(
            folder_pointer,
            ctypes.POINTER(ctypes.c_void_p),
        ).contents.value = ctypes.cast(self.folder_buffer, ctypes.c_void_p).value
        return 0

    def _voxrigor_co_task_mem_free(self, pointer: object) -> None:
        self.freed_folder_pointers.append(
            int(ctypes.cast(pointer, ctypes.c_void_p).value or 0)
        )


class _FakeAdvapi32:
    def __init__(self, *, free_failure: bool = False) -> None:
        self.free_failure = free_failure
        self.freed_sids: list[int] = []
        self.sid_string_buffer = ctypes.create_unicode_buffer("S-1-15-2-123456789")
        self.sid_string_frees: list[int] = []
        self.convert_sid_success = True
        self.sid_string_buffer = ctypes.create_unicode_buffer("S-1-15-2-123456789")
        self.sid_string_frees: list[int] = []
        self.null_sid_string = False
        self.null_sid_string_free_result = 0

    def FreeSid(self, sid: object) -> int:
        value = int(ctypes.cast(sid, ctypes.c_void_p).value or 0)
        self.freed_sids.append(value)
        return value if self.free_failure else 0

    def EqualSid(self, left: object, right: object) -> int:
        left_value = int(ctypes.cast(left, ctypes.c_void_p).value or 0)
        right_value = int(ctypes.cast(right, ctypes.c_void_p).value or 0)
        equivalent = {left_value, right_value} == {0x12345678, 0xABCDEF00}
        return int(equivalent or left_value == right_value)

    def ConvertSidToStringSidW(self, _sid: object, output_pointer: object) -> int:
        value = (
            ctypes.cast(self.sid_string_buffer, ctypes.c_void_p).value
            if self.convert_sid_success
            else None
        )
        ctypes.cast(
            output_pointer,
            ctypes.POINTER(ctypes.c_void_p),
        ).contents.value = value
        return int(self.convert_sid_success)

    def LocalFree(self, pointer: object) -> int:
        self.sid_string_frees.append(
            int(ctypes.cast(pointer, ctypes.c_void_p).value or 0)
        )
        return 0

    def ConvertSidToStringSidW(self, sid: object, string_pointer: object) -> int:
        _ = int(ctypes.cast(sid, ctypes.c_void_p).value or 0)
        value = (
            0
            if self.null_sid_string
            else ctypes.cast(self.sid_string_buffer, ctypes.c_void_p).value
        )
        ctypes.cast(
            string_pointer,
            ctypes.POINTER(ctypes.c_void_p),
        ).contents.value = value
        return 1

    def LocalFree(self, pointer: object) -> int:
        value = int(ctypes.cast(pointer, ctypes.c_void_p).value or 0)
        self.sid_string_frees.append(value)
        return self.null_sid_string_free_result


class _FakeKernel32:
    def __init__(
        self,
        *,
        initialize_success: bool = True,
        update_success: bool = True,
        inheritable_handles: tuple[int, ...] = (0x1111, 0x2222, 0x3333, 0x4444),
        pipe_handles: tuple[int, ...] = (0x1111, 0x2222, 0x3333),
        get_handle_info_failure: bool = False,
        fail_attribute: int | None = None,
    ) -> None:
        self.initialize_success = initialize_success
        self.update_success = update_success
        self.inheritable_handles = set(inheritable_handles)
        self.pipe_handles = set(pipe_handles)
        self.get_handle_info_failure = get_handle_info_failure
        self.fail_attribute = fail_attribute
        self.initialize_calls = 0
        self.attribute_count: int | None = None
        self.updated_attributes: list[int] = []
        self.updated_capabilities: windows_appcontainer._SecurityCapabilities | None = None
        self.updated_handles: tuple[int, ...] | None = None
        self.deleted_lists: list[int] = []

    def InitializeProcThreadAttributeList(
        self,
        attribute_list: object,
        _count: int,
        _flags: int,
        size_pointer: object,
    ) -> int:
        self.initialize_calls += 1
        self.attribute_count = _count
        ctypes.cast(size_pointer, ctypes.POINTER(ctypes.c_size_t)).contents.value = 128
        if attribute_list is None:
            return 0
        return int(self.initialize_success)

    def UpdateProcThreadAttribute(
        self,
        _attribute_list: object,
        _flags: int,
        attribute: int,
        value: object,
        _size: int,
        _previous: object,
        _returned: object,
    ) -> int:
        self.updated_attributes.append(attribute)
        if attribute == windows_appcontainer._PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES:
            self.updated_capabilities = ctypes.cast(
                value,
                ctypes.POINTER(windows_appcontainer._SecurityCapabilities),
            ).contents
        elif attribute == windows_appcontainer._PROC_THREAD_ATTRIBUTE_HANDLE_LIST:
            count = _size // ctypes.sizeof(ctypes.c_void_p)
            handle_array = ctypes.cast(
                value,
                ctypes.POINTER(ctypes.c_void_p * count),
            ).contents
            self.updated_handles = tuple(int(handle or 0) for handle in handle_array)
        return int(self.update_success and attribute != self.fail_attribute)

    def GetHandleInformation(self, handle: object, flags_pointer: object) -> int:
        value = int(ctypes.cast(handle, ctypes.c_void_p).value or 0)
        if self.get_handle_info_failure:
            return 0
        flags = (
            windows_appcontainer._HANDLE_FLAG_INHERIT if value in self.inheritable_handles else 0
        )
        ctypes.cast(flags_pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value = flags
        return 1

    def GetFileType(self, handle: object) -> int:
        value = int(ctypes.cast(handle, ctypes.c_void_p).value or 0)
        return windows_appcontainer._FILE_TYPE_PIPE if value in self.pipe_handles else 1

    def DeleteProcThreadAttributeList(self, attribute_list: object) -> None:
        self.deleted_lists.append(int(ctypes.cast(attribute_list, ctypes.c_void_p).value or 0))


def _fake_apis(
    monkeypatch: pytest.MonkeyPatch,
    *,
    userenv: _FakeUserenv | None = None,
    advapi32: _FakeAdvapi32 | None = None,
    kernel32: _FakeKernel32 | None = None,
) -> tuple[_FakeUserenv, _FakeAdvapi32, _FakeKernel32]:
    selected_userenv = userenv or _FakeUserenv()
    selected_advapi32 = advapi32 or _FakeAdvapi32()
    selected_kernel32 = kernel32 or _FakeKernel32()
    monkeypatch.setattr(windows_appcontainer, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(
        windows_appcontainer,
        "_load_windows_apis",
        lambda: (selected_userenv, selected_advapi32, selected_kernel32),
    )
    monkeypatch.setattr(windows_appcontainer.ctypes, "get_last_error", lambda: 122, raising=False)
    return selected_userenv, selected_advapi32, selected_kernel32


def test_appcontainer_api_loader_fails_closed_on_non_windows_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_appcontainer, "os", SimpleNamespace(name="posix"))
    with pytest.raises(WindowsAppContainerError, match="only on Windows"):
        windows_appcontainer._load_windows_apis()


def test_appcontainer_api_loader_rejects_missing_windows_loader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_appcontainer, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(windows_appcontainer.ctypes, "WinDLL", None, raising=False)
    with pytest.raises(WindowsAppContainerError, match="loader is unavailable"):
        windows_appcontainer._load_windows_apis()


def test_appcontainer_profile_validates_display_name_and_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_apis(monkeypatch)
    with pytest.raises(ValueError, match="display_name"):
        WindowsAppContainerProfile("VoxRigor-Bad-Display", display_name="")
    with pytest.raises(ValueError, match="description"):
        WindowsAppContainerProfile("VoxRigor-Bad-Description", description="")


def test_appcontainer_profiles_fail_closed_on_non_windows_hosts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_appcontainer, "os", SimpleNamespace(name="posix"))
    with pytest.raises(WindowsAppContainerError, match="only on Windows"):
        WindowsAppContainerProfile("VoxRigor-Test")


@pytest.mark.parametrize(
    "name",
    [
        "",
        "not/a/name",
        "name\\with\\slashes",
        "x" * 65,
        "name-with-emoji-🔒",
    ],
)
def test_appcontainer_profile_rejects_invalid_names(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    _fake_apis(monkeypatch)
    with pytest.raises(ValueError, match="AppContainer name"):
        WindowsAppContainerProfile.__new__(WindowsAppContainerProfile).__init__(name)


def test_appcontainer_profile_creates_and_reuses_profiles_and_frees_sids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    userenv, advapi32, _kernel32 = _fake_apis(
        monkeypatch,
        userenv=_FakeUserenv(create_statuses=(0, windows_appcontainer._HRESULT_ALREADY_EXISTS)),
    )
    profile = WindowsAppContainerProfile("VoxRigor-Test")
    assert profile.created
    assert profile.sid == 0x12345678

    reused = WindowsAppContainerProfile("VoxRigor-Test")
    assert not reused.created
    assert reused.sid != profile.sid
    assert reused.same_sid(profile)
    assert userenv.derive_calls == ["VoxRigor-Test"]

    unrelated_userenv, _unrelated_advapi32, _unrelated_kernel32 = _fake_apis(
        monkeypatch,
        userenv=_FakeUserenv(create_sid=0xDEADBEEF),
    )
    unrelated = WindowsAppContainerProfile("VoxRigor-Unrelated")
    assert not profile.same_sid(unrelated)
    unrelated.close()

    reused.close()
    profile.close()
    assert advapi32.freed_sids == [0xABCDEF00, 0x12345678]
    assert unrelated_userenv.create_calls == ["VoxRigor-Unrelated"]
    with pytest.raises(WindowsAppContainerError, match="already been released"):
        _ = profile.sid
    profile.delete_profile()
    assert userenv.delete_calls == ["VoxRigor-Test"]



def test_appcontainer_profile_resolves_and_frees_its_local_data_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    userenv, advapi32, _kernel32 = _fake_apis(monkeypatch)
    profile = WindowsAppContainerProfile("VoxRigor-Folder")
    try:
        assert profile.local_data_folder() == userenv.folder_path
        assert userenv.folder_calls == ["S-1-15-2-123456789"]
        assert len(userenv.freed_folder_pointers) == 1
        assert len(advapi32.sid_string_frees) == 1
    finally:
        profile.close()


@pytest.mark.parametrize("failure", ["null-sid-string", "folder-failed", "null-folder"])
def test_appcontainer_profile_folder_lookup_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    userenv, advapi32, _kernel32 = _fake_apis(monkeypatch)
    profile = WindowsAppContainerProfile("VoxRigor-Folder-Failure")
    if failure == "null-sid-string":
        advapi32.null_sid_string = True
    elif failure == "folder-failed":
        userenv.GetAppContainerFolderPath = lambda _sid, _path: 0x80070005  # type: ignore[method-assign]
    else:
        def null_folder(_sid: str, folder_pointer: object) -> int:
            ctypes.cast(
                folder_pointer,
                ctypes.POINTER(ctypes.c_void_p),
            ).contents.value = None
            return 0
        userenv.GetAppContainerFolderPath = null_folder  # type: ignore[method-assign]

    expected = {
        "null-sid-string": "ConvertSidToStringSidW",
        "folder-failed": "GetAppContainerFolderPath",
        "null-folder": "null folder path",
    }[failure]
    with pytest.raises(WindowsAppContainerError, match=expected):
        profile.local_data_folder()
    profile.close()



def test_appcontainer_profile_resolves_and_frees_its_local_data_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    userenv, advapi32, _kernel32 = _fake_apis(monkeypatch)
    profile = WindowsAppContainerProfile("VoxRigor-Folder")
    try:
        assert profile.local_data_folder() == userenv.folder_path
        assert userenv.folder_calls == ["S-1-15-2-123456789"]
        assert len(userenv.freed_folder_pointers) == 1
        assert len(advapi32.sid_string_frees) == 1
    finally:
        profile.close()


@pytest.mark.parametrize("failure", ["sid-conversion", "folder-lookup", "null-folder"])
def test_appcontainer_profile_folder_lookup_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    userenv, advapi32, _kernel32 = _fake_apis(monkeypatch)
    profile = WindowsAppContainerProfile("VoxRigor-Folder-Failure")
    if failure == "sid-conversion":
        advapi32.convert_sid_success = False
        expected = "ConvertSidToStringSidW"
    elif failure == "folder-lookup":
        userenv.folder_status = 0x80070005
        expected = "GetAppContainerFolderPath"
    else:
        userenv.null_folder_path = True
        expected = "null folder path"

    with pytest.raises(WindowsAppContainerError, match=expected):
        profile.local_data_folder()
    profile.close()


def test_appcontainer_profile_surfaces_create_and_derive_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    userenv = _FakeUserenv(create_statuses=(0x80070005,))
    _fake_apis(monkeypatch, userenv=userenv)
    with pytest.raises(WindowsAppContainerError, match="CreateAppContainerProfile.*80070005"):
        WindowsAppContainerProfile("VoxRigor-Denied")

    userenv = _FakeUserenv(
        create_statuses=(windows_appcontainer._HRESULT_ALREADY_EXISTS,),
        derive_status=0x80070005,
    )
    _fake_apis(monkeypatch, userenv=userenv)
    with pytest.raises(WindowsAppContainerError, match="DeriveAppContainerSid.*80070005"):
        WindowsAppContainerProfile("VoxRigor-Derive-Failed")


def test_appcontainer_profile_rejects_null_sid_and_attempts_to_remove_new_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    userenv = _FakeUserenv()
    userenv.CreateAppContainerProfile = lambda *_args: 0
    _fake_apis(monkeypatch, userenv=userenv)
    with pytest.raises(WindowsAppContainerError, match="null SID"):
        WindowsAppContainerProfile("VoxRigor-Null-Sid")
    assert userenv.delete_calls == ["VoxRigor-Null-Sid"]


def test_appcontainer_profile_rejects_close_while_launch_attributes_are_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _userenv, advapi32, kernel32 = _fake_apis(monkeypatch)
    profile = WindowsAppContainerProfile("VoxRigor-Lease")
    attributes = WindowsAppContainerLaunchAttributes(profile, (0x1111, 0x2222, 0x3333))

    with pytest.raises(WindowsAppContainerError, match="Close launch attributes"):
        profile.close()
    with pytest.raises(WindowsAppContainerError, match="launch attributes still reference"):
        profile.delete_profile()

    attributes.close()
    with pytest.raises(WindowsAppContainerError, match="Release the AppContainer SID"):
        profile.delete_profile()
    profile.close()
    assert advapi32.freed_sids == [0x12345678]
    assert len(kernel32.deleted_lists) == 1
    attributes.close()


def test_appcontainer_launch_attributes_set_empty_capabilities_and_startup_info(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _userenv, _advapi32, kernel32 = _fake_apis(monkeypatch)
    profile = WindowsAppContainerProfile("VoxRigor-Attrs")
    with WindowsAppContainerLaunchAttributes(profile, (0x1111, 0x2222, 0x3333)) as attributes:
        assert attributes.attribute_list > 0
        assert attributes.startup_info.StartupInfo.cb == ctypes.sizeof(
            windows_appcontainer._StartupInfoEx
        )
        assert attributes.startup_info.lpAttributeList == attributes.attribute_list
        assert attributes.capability_count == 0
        assert kernel32.attribute_count == 2
        assert kernel32.updated_attributes == [
            windows_appcontainer._PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
            windows_appcontainer._PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
        ]
        assert kernel32.updated_handles == (0x1111, 0x2222, 0x3333)
        assert attributes.inherited_handles == (0x1111, 0x2222, 0x3333)
        assert kernel32.updated_capabilities is not None
        assert kernel32.updated_capabilities.AppContainerSid == profile.sid
        assert kernel32.updated_capabilities.CapabilityCount == 0

    profile.close()


def test_appcontainer_attribute_update_failure_deletes_initialized_list_and_releases_sid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _userenv, advapi32, kernel32 = _fake_apis(
        monkeypatch,
        kernel32=_FakeKernel32(update_success=False),
    )
    profile = WindowsAppContainerProfile("VoxRigor-Attr-Failed")
    with pytest.raises(WindowsAppContainerError, match="UpdateProcThreadAttribute"):
        WindowsAppContainerLaunchAttributes(profile, (0x1111, 0x2222, 0x3333))
    profile.close()
    assert advapi32.freed_sids == [0x12345678]
    assert len(kernel32.deleted_lists) == 1


def test_appcontainer_attribute_initialization_failure_releases_sid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _userenv, advapi32, _kernel32 = _fake_apis(
        monkeypatch,
        kernel32=_FakeKernel32(initialize_success=False),
    )
    profile = WindowsAppContainerProfile("VoxRigor-Init-Failed")
    with pytest.raises(WindowsAppContainerError, match="InitializeProcThreadAttributeList"):
        WindowsAppContainerLaunchAttributes(profile, (0x1111, 0x2222, 0x3333))
    profile.close()
    assert advapi32.freed_sids == [0x12345678]


def test_appcontainer_attribute_list_rejects_unsafe_handle_allowlists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_apis(monkeypatch)
    profile = WindowsAppContainerProfile("VoxRigor-Bad-Handles")
    try:
        with pytest.raises(ValueError, match="non-empty"):
            WindowsAppContainerLaunchAttributes(profile, ())
        with pytest.raises(ValueError, match="positive integer"):
            WindowsAppContainerLaunchAttributes(profile, (0,))
        with pytest.raises(ValueError, match="duplicate"):
            WindowsAppContainerLaunchAttributes(profile, (0x1111, 0x1111))
        with pytest.raises(WindowsAppContainerError, match="HANDLE_FLAG_INHERIT"):
            WindowsAppContainerLaunchAttributes(profile, (0x9999,))
        with pytest.raises(WindowsAppContainerError, match="Only pipe handles"):
            WindowsAppContainerLaunchAttributes(profile, (0x1111, 0x4444))
    finally:
        profile.close()


def test_appcontainer_attribute_list_surfaces_handle_validation_and_update_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_apis(
        monkeypatch,
        kernel32=_FakeKernel32(get_handle_info_failure=True),
    )
    profile = WindowsAppContainerProfile("VoxRigor-Handle-Query-Failed")
    with pytest.raises(WindowsAppContainerError, match="GetHandleInformation"):
        WindowsAppContainerLaunchAttributes(profile, (0x1111,))
    profile.close()

    _userenv, advapi32, kernel32 = _fake_apis(
        monkeypatch,
        kernel32=_FakeKernel32(
            fail_attribute=windows_appcontainer._PROC_THREAD_ATTRIBUTE_HANDLE_LIST
        ),
    )
    profile = WindowsAppContainerProfile("VoxRigor-Handle-Update-Failed")
    with pytest.raises(WindowsAppContainerError, match="HANDLE_LIST"):
        WindowsAppContainerLaunchAttributes(profile, (0x1111, 0x2222))
    profile.close()
    assert advapi32.freed_sids == [0x12345678]
    assert len(kernel32.deleted_lists) == 1


@pytest.mark.skipif(os.name != "nt", reason="Native AppContainer profile test requires Windows")
def test_native_appcontainer_profile_and_startup_attribute_lifetime() -> None:
    name = f"VoxRigor-Test-{uuid.uuid4().hex[:16]}"
    profile = WindowsAppContainerProfile(name)
    kernel32 = profile._kernel32

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [
            ("nLength", ctypes.c_uint32),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", ctypes.c_int),
        ]

    security_attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), None, 1)
    read_handle = ctypes.c_void_p()
    write_handle = ctypes.c_void_p()
    try:
        assert profile.sid > 0
        with WindowsAppContainerProfile(name) as reused:
            assert not reused.created
            assert reused.same_sid(profile)
        assert kernel32.CreatePipe(
            ctypes.byref(read_handle),
            ctypes.byref(write_handle),
            ctypes.byref(security_attributes),
            0,
        )
        with WindowsAppContainerLaunchAttributes(
            profile,
            (int(read_handle.value), int(write_handle.value)),
        ) as attributes:
            assert attributes.attribute_list > 0
            assert attributes.capability_count == 0
            assert set(attributes.inherited_handles) == {
                int(read_handle.value),
                int(write_handle.value),
            }
            assert attributes.startup_info.lpAttributeList == attributes.attribute_list
    finally:
        if read_handle.value:
            kernel32.CloseHandle(read_handle)
        if write_handle.value:
            kernel32.CloseHandle(write_handle)
        profile.close()
        profile.delete_profile()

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


class _FakeAdvapi32:
    def __init__(self, *, free_failure: bool = False) -> None:
        self.free_failure = free_failure
        self.freed_sids: list[int] = []

    def FreeSid(self, sid: object) -> int:
        value = int(ctypes.cast(sid, ctypes.c_void_p).value or 0)
        self.freed_sids.append(value)
        return value if self.free_failure else 0

    def EqualSid(self, left: object, right: object) -> int:
        left_value = int(ctypes.cast(left, ctypes.c_void_p).value or 0)
        right_value = int(ctypes.cast(right, ctypes.c_void_p).value or 0)
        equivalent = {left_value, right_value} == {0x12345678, 0xABCDEF00}
        return int(equivalent or left_value == right_value)


class _FakeKernel32:
    def __init__(self, *, initialize_success: bool = True, update_success: bool = True) -> None:
        self.initialize_success = initialize_success
        self.update_success = update_success
        self.initialize_calls = 0
        self.updated_attribute: int | None = None
        self.updated_capabilities: windows_appcontainer._SecurityCapabilities | None = None
        self.deleted_lists: list[int] = []

    def InitializeProcThreadAttributeList(
        self,
        attribute_list: object,
        _count: int,
        _flags: int,
        size_pointer: object,
    ) -> int:
        self.initialize_calls += 1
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
        self.updated_attribute = attribute
        self.updated_capabilities = ctypes.cast(
            value,
            ctypes.POINTER(windows_appcontainer._SecurityCapabilities),
        ).contents
        return int(self.update_success)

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
    attributes = WindowsAppContainerLaunchAttributes(profile)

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
    with WindowsAppContainerLaunchAttributes(profile) as attributes:
        assert attributes.attribute_list > 0
        assert attributes.startup_info.StartupInfo.cb == ctypes.sizeof(
            windows_appcontainer._StartupInfoEx
        )
        assert attributes.startup_info.lpAttributeList == attributes.attribute_list
        assert attributes.capability_count == 0
        assert kernel32.updated_attribute == (
            windows_appcontainer._PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES
        )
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
        WindowsAppContainerLaunchAttributes(profile)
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
        WindowsAppContainerLaunchAttributes(profile)
    profile.close()
    assert advapi32.freed_sids == [0x12345678]


@pytest.mark.skipif(os.name != "nt", reason="Native AppContainer profile test requires Windows")
def test_native_appcontainer_profile_and_startup_attribute_lifetime() -> None:
    name = f"VoxRigor-Test-{uuid.uuid4().hex[:16]}"
    profile = WindowsAppContainerProfile(name)
    try:
        assert profile.sid > 0
        with WindowsAppContainerProfile(name) as reused:
            assert not reused.created
            assert reused.sid != profile.sid
            assert reused.same_sid(profile)
        with WindowsAppContainerLaunchAttributes(profile) as attributes:
            assert attributes.attribute_list > 0
            assert attributes.capability_count == 0
            assert attributes.startup_info.lpAttributeList == attributes.attribute_list
    finally:
        profile.close()
        profile.delete_profile()

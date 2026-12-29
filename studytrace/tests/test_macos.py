import pytest

from studytrace import macos


@pytest.mark.parametrize("call", [macos.screens, macos.frontmost_app, macos.windows, lambda: macos.pump(0.0)])
def test_another_system_is_named_instead_of_an_import_error(monkeypatch, call):
    monkeypatch.setattr(macos.sys, "platform", "win32")
    with pytest.raises(NotImplementedError, match="macOS and Linux only.*win32"):
        call()

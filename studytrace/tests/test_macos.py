import pytest

from studytrace import macos


@pytest.mark.parametrize(
    "call",
    [
        lambda: macos.screens(),
        lambda: macos.frontmost_app(),
        lambda: macos.pump(0.0),
        lambda: macos.show_flash_marker(0, ((0, "white"), (100, "black"))),
    ],
)
def test_every_macos_function_fails_clearly_on_another_os(monkeypatch, call):
    monkeypatch.setattr(macos.sys, "platform", "linux")
    with pytest.raises(NotImplementedError, match="macOS only.*linux"):
        call()

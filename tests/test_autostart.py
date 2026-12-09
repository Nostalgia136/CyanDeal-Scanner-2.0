from desktop_app import startup_is_ready


def test_autostart_requires_preference_and_telegram_configuration():
    assert startup_is_ready(True, "token", "-100123", ["channel"])
    assert not startup_is_ready(False, "token", "-100123", ["channel"])
    assert not startup_is_ready(True, "", "-100123", ["channel"])
    assert not startup_is_ready(True, "token", "", ["channel"])
    assert not startup_is_ready(True, "token", "-100123", [])

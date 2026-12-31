from app.service import Service


def test_register():
    assert Service().register(' X ') == 'x'

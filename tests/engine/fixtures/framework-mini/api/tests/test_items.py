from app.routers.items import create_item, read_item


def test_create_then_read():
    created = create_item("widget")
    assert read_item(created["id"])["name"] == "widget"

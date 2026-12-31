class ItemStore:
    def __init__(self):
        self._items = {}

    def add(self, name: str) -> int:
        item_id = len(self._items) + 1
        self._items[item_id] = name
        return item_id

    def get(self, item_id: int):
        return self._items.get(item_id)


STORE = ItemStore()

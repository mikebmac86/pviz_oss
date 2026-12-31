from app.core import Store, normalize


class Service:
    def __init__(self):
        self.store = Store()

    def register(self, name: str) -> str:
        key = normalize(name)
        self.store.put(key, True)
        return key

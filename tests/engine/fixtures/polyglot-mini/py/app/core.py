def normalize(value: str) -> str:
    return value.strip().lower()


class Store:
    def __init__(self):
        self.items = {}

    def put(self, key, value):
        self.items[normalize(key)] = value

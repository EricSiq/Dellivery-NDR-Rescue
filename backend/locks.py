"""Process-local locks retained while callers hold or await them."""
import asyncio
from weakref import WeakValueDictionary


class LockPool:
    def __init__(self):
        self.locks = WeakValueDictionary()

    def __getitem__(self, key):
        lock = self.locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self.locks[key] = lock
        return lock

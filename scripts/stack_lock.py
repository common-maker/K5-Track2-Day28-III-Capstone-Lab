import json
import time
from pathlib import Path

LOCK = Path.home() / ".vin-day28-stack.lock"


def holder(path=None):
    try:
        return json.loads((path or LOCK).read_text())["owner"]
    except FileNotFoundError:
        return None


def acquire(owner, path=None, stale_after_seconds=7200):
    path = path or LOCK
    if not owner:
        raise RuntimeError("Set VIN_LANE")
    try:
        with path.open("x") as file:
            json.dump({"owner": owner, "at": time.time()}, file)
    except FileExistsError:
        current = holder(path)
        if current == owner:
            return
        if time.time() - path.stat().st_mtime < stale_after_seconds:
            raise RuntimeError(f"Stack held by {current}")
        path.unlink()
        acquire(owner, path)


def require_holder(owner, path=None):
    if owner is not None and (current := holder(path)) != owner:
        raise RuntimeError(f"Stack requires lock for {owner}, holder: {current}")


def release(owner, path=None):
    if not owner:
        raise RuntimeError("Set VIN_LANE")
    require_holder(owner, path)
    (path or LOCK).unlink()

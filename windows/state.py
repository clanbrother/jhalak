"""Settings shared by the phone and the laptop. The laptop keeps the master copy."""
import json
import os
import secrets
import threading

DEFAULTS = {
    "name": "", "role": "", "extra": "Growyourbrand.in", "overlay": True,
    "framing": False, "smooth": True, "steady": True, "buffer": True, "light": 50, "mirror": False,
    "front": True, "zoom": 0, "torch": False, "brb": False,
}
NOT_SAVED = {"torch", "brb"}  # never start a call with these on


def clean(patch):
    """Keeps only known settings with sensible values."""
    result = {}
    if not isinstance(patch, dict):
        return result
    for key, value in patch.items():
        default = DEFAULTS.get(key)
        if isinstance(default, bool):
            if isinstance(value, bool):
                result[key] = value
        elif isinstance(default, int):
            if isinstance(value, int) and not isinstance(value, bool):
                result[key] = max(0, min(100, value))
        elif isinstance(default, str) and isinstance(value, str):
            result[key] = " ".join(value.split())[:60]
    return result


class Store:
    def __init__(self, folder):
        self.path = os.path.join(folder, "settings.json")
        self.lock = threading.Lock()
        try:
            with open(self.path, encoding="utf-8") as handle:
                saved = json.load(handle)
        except (OSError, ValueError):
            saved = {}
        token = saved.get("token") if isinstance(saved, dict) else None
        self.token = token or secrets.token_hex(16)
        self.values = {**DEFAULTS, **{k: v for k, v in clean(saved).items() if k not in NOT_SAVED}}
        os.makedirs(folder, exist_ok=True)
        self.save()

    def snapshot(self):
        with self.lock:
            return dict(self.values)

    def update(self, patch):
        """Applies a change and returns only what actually changed."""
        with self.lock:
            changed = {k: v for k, v in clean(patch).items() if self.values[k] != v}
            self.values.update(changed)
        if changed:
            self.save()
        return changed

    def save(self):
        with self.lock:
            data = {k: v for k, v in self.values.items() if k not in NOT_SAVED}
            data["token"] = self.token
            try:
                with open(self.path + ".tmp", "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
                os.replace(self.path + ".tmp", self.path)
            except OSError:
                pass

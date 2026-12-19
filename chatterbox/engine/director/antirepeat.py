"""Anti-repetition: recent-line memory, trigram similarity and per-line cooldowns.

Real chat repeats itself; a simulated one that repeats *verbatim* breaks the illusion
immediately. Three checks, all local and cheap:

1. A line id may not be reused within its cooldown (default 45 minutes).
2. A candidate may not be too similar (trigram Jaccard) to anything said by anyone in the
   recent window (default 30 minutes), after slot filling.
3. A persona may not say the same catchphrase twice within the window.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable

_WORD = re.compile(r"[a-záéíóúñü0-9']+")


def trigrams(text: str) -> set[str]:
    words = _WORD.findall(text.lower())
    if len(words) < 3:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + 3]) for i in range(len(words) - 2)}


def similarity(a: str, b: str) -> float:
    ta, tb = trigrams(a), trigrams(b)
    if not ta or not tb:
        return 1.0 if a.strip().lower() == b.strip().lower() else 0.0
    return len(ta & tb) / len(ta | tb)


class AntiRepeat:
    def __init__(
        self,
        window_s: float = 30 * 60,
        line_cooldown_s: float = 45 * 60,
        max_similarity: float = 0.5,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.window_s = window_s
        self.line_cooldown_s = line_cooldown_s
        self.max_similarity = max_similarity
        self.clock = clock
        self._recent: deque[tuple[float, str, str]] = deque(maxlen=2000)  # (ts, persona, text)
        self._line_last: dict[str, float] = {}
        self.rejections = {"cooldown": 0, "similar": 0, "catchphrase": 0}

    def line_available(self, line_key: str, cooldown_s: float | None = None) -> bool:
        last = self._line_last.get(line_key)
        if last is None:
            return True
        ok = self.clock() - last >= (self.line_cooldown_s if cooldown_s is None else cooldown_s)
        if not ok:
            self.rejections["cooldown"] += 1
        return ok

    def text_ok(self, text: str, persona: str | None = None, catchphrases: list[str] | None = None) -> bool:
        now = self.clock()
        low = text.lower()
        for ts, who, said in reversed(self._recent):
            if now - ts > self.window_s:
                break
            if similarity(text, said) > self.max_similarity:
                self.rejections["similar"] += 1
                return False
            if persona and who == persona and catchphrases:
                for c in catchphrases:
                    if c.lower() in low and c.lower() in said.lower():
                        self.rejections["catchphrase"] += 1
                        return False
        return True

    def record(self, line_key: str | None, persona: str, text: str) -> None:
        now = self.clock()
        if line_key:
            self._line_last[line_key] = now
        self._recent.append((now, persona, text))

    def recent(self, seconds: float | None = None) -> list[tuple[float, str, str]]:
        now = self.clock()
        lim = self.window_s if seconds is None else seconds
        return [r for r in self._recent if now - r[0] <= lim]

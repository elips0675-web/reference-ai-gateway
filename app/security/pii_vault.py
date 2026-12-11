"""Маскирование ПДн до внешней модели и обратная подстановка.

Псевдонимы живут в памяти одного запроса: сохранять таблицу соответствия
в БД или логах — значит хранить те же ПДн ещё раз, только в другом месте.

Стриминг: `[EMAIL_1]` может прийти разорванным на границах чанков, поэтому
демаскирование буферизует незакрытый `[` до `]` (или до предельной длины).
"""

import re
from collections.abc import AsyncIterator
from typing import ClassVar


class EphemeralPIIVault:
    PATTERNS: ClassVar[tuple[tuple[str, re.Pattern[str]], ...]] = (
        (
            "EMAIL",
            re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        ),
        (
            "PHONE",
            re.compile(
                r"(?:\+375|\+7|8)[\s\-]?\(?\d{2,3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"
            ),
        ),
        ("PASSPORT_BY", re.compile(r"\b[A-Z]{2}\d{7}\b")),
        ("CARD", re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{4}\b")),
    )
    PLACEHOLDER_RE: ClassVar[re.Pattern[str]] = re.compile(r"\[([A-Z_]+_\d+)\]")
    MAX_PLACEHOLDER_LEN: ClassVar[int] = 24

    def __init__(self) -> None:
        self._forward: dict[str, str] = {}
        self._reverse: dict[str, str] = {}
        self._counters: dict[str, int] = {}

    def mask(self, text: str) -> str:
        masked = text
        for label, pattern in self.PATTERNS:

            def replace(match: re.Match[str], label: str = label) -> str:
                raw = match.group(0)
                if raw in self._forward:
                    return self._forward[raw]
                index = self._counters.get(label, 0) + 1
                self._counters[label] = index
                token = f"[{label}_{index}]"
                self._forward[raw] = token
                self._reverse[token] = raw
                return token

            masked = pattern.sub(replace, masked)
        return masked

    def unmask_text(self, text: str) -> str:
        return self.PLACEHOLDER_RE.sub(
            lambda match: self._reverse.get(match.group(0), match.group(0)),
            text,
        )

    async def unmask_stream(self, chunks: AsyncIterator[str]) -> AsyncIterator[str]:
        buffer = ""
        async for chunk in chunks:
            buffer += chunk
            while "[" in buffer:
                start = buffer.index("[")
                if start > 0:
                    yield buffer[:start]
                    buffer = buffer[start:]

                end = buffer.find("]")
                if end != -1:
                    yield self.unmask_text(buffer[: end + 1])
                    buffer = buffer[end + 1 :]
                elif len(buffer) > self.MAX_PLACEHOLDER_LEN:
                    yield buffer
                    buffer = ""
                else:
                    break

            if "[" not in buffer and buffer:
                yield buffer
                buffer = ""

        if buffer:
            yield self.unmask_text(buffer)

"""Agent 本次会话内「实际读取过的证据」记录，用于引用校验。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Evidence:
    path: str
    start_line: int
    end_line: int
    text: str
    source: str  # 由哪个工具产生：search_code / read_file / grep / references

    def overlaps(self, path: str, start_line: int, end_line: int) -> bool:
        return self.path == path and self.start_line <= end_line and start_line <= self.end_line

from app.agent.citation import collect_citations, extract_identifiers, verify_citations
from app.agent.evidence import Evidence

EVIDENCE = [Evidence("pkg/auth.py", 12, 15, "def login(...):\n    ...", "read_file")]
FILE_LINES = {"pkg/auth.py": 23}


def test_collect_merges_structured_and_inline() -> None:
    cits = collect_citations(
        [{"path": "./pkg/auth.py", "start_line": 12, "end_line": 15}],
        "见 [pkg/auth.py:12-15]，另见 [README.md:3]。",
    )
    assert cits == [
        {"path": "pkg/auth.py", "start_line": 12, "end_line": 15},
        {"path": "README.md", "start_line": 3, "end_line": 3},
    ]


def test_verify_passes_when_range_overlaps_evidence() -> None:
    checks = verify_citations(
        [{"path": "pkg/auth.py", "start_line": 13, "end_line": 14}], "答案", EVIDENCE, FILE_LINES
    )
    assert len(checks) == 1 and checks[0].verified and checks[0].snippet.startswith("def login")


def test_verify_rejects_unread_range() -> None:
    checks = verify_citations(
        [{"path": "pkg/auth.py", "start_line": 1, "end_line": 5}], "答案", EVIDENCE, FILE_LINES
    )
    assert checks[0].verified is False
    assert "实际读取" in checks[0].reason


def test_verify_rejects_out_of_range_and_unknown_file() -> None:
    checks = verify_citations(
        [
            {"path": "pkg/auth.py", "start_line": 20, "end_line": 30},
            {"path": "nope.py", "start_line": 1, "end_line": 2},
            {"path": "pkg/auth.py", "start_line": 15, "end_line": 12},
        ],
        "答案",
        EVIDENCE,
        FILE_LINES,
    )
    assert [c.verified for c in checks] == [False, False, True]
    assert "超出文件范围" in checks[0].reason
    assert "不在索引" in checks[1].reason
    # 区间倒置时归一化为单行 15-15，仍在已读证据 12-15 内，可通过
    assert checks[2].start_line == 15 and checks[2].end_line == 15


def test_identifier_soft_check() -> None:
    assert extract_identifiers("调用 `UserService.login` 和 `check_password`") == [
        "UserService",
        "login",
        "check_password",
    ]
    checks = verify_citations(
        [{"path": "pkg/auth.py", "start_line": 12, "end_line": 15}],
        "登录在 `UserService.login` 中完成。",
        EVIDENCE,
        FILE_LINES,
    )
    assert checks[0].verified is True
    assert "UserService" in checks[0].missing_identifiers

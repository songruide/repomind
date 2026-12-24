from app.store.fts import build_match_query, fts_body, tokenize


def test_tokenize_cjk_and_identifiers() -> None:
    tokens = tokenize("导出 exportPptx chunk_text")
    assert "导" in tokens and "出" in tokens
    assert "exportpptx" in tokens and "export" in tokens and "pptx" in tokens
    assert "chunk_text" in tokens and "chunk" in tokens and "text" in tokens


def test_fts_body_keeps_order_and_cjk_single_chars() -> None:
    body = fts_body("用户登录")
    assert body == "用 户 登 录"


def test_build_match_query_cjk_bigrams() -> None:
    assert build_match_query("用户登录") == '"用 户" OR "户 登" OR "登 录"'
    assert build_match_query("查") == '"查"'
    assert build_match_query("") == ""


def test_build_match_query_identifier_subwords() -> None:
    q = build_match_query("hash_password")
    assert '"hash_password"' in q and '"hash"' in q and '"password"' in q


def test_build_match_query_mixed() -> None:
    q = build_match_query("导出 PPTX")
    assert '"导 出"' in q and '"pptx"' in q and " OR " in q

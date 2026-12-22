from query.comments import strip_comments


def test_removes_comments():
    assert strip_comments("-- it's a note\nSELECT 1; -- end") == "\nSELECT 1; "


def test_keeps_dashes_inside_quotes():
    sql = "INSERT INTO notes VALUES (1, 'a -- b', \"c--d\", 'it''s -- ok');"
    assert strip_comments(sql) == sql
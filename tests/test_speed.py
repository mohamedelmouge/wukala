from wukala.speed import advice_ar, classify


def test_cpu_partial_gpu():
    rows = classify([
        {"name": "a", "size": 4000, "size_vram": 0},
        {"name": "b", "size": 4000, "size_vram": 2000},
        {"name": "c", "size": 4000, "size_vram": 4000},
    ])
    assert [r["verdict"] for r in rows] == ["cpu", "partial", "gpu"]
    assert rows[1]["gpu_pct"] == 50
    text = " ".join(advice_ar(rows))
    assert "CPU" in text and "smoke --fast" in text


def test_empty_list_says_nothing_loaded():
    assert "مفيش موديل" in advice_ar([])[0]

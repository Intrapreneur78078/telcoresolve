from app.rag.store import rrf


def test_item_in_both_lists_beats_item_in_one():
    fused = [item for item, _ in rrf([["a", "b", "c"], ["b", "d"]])]
    assert fused[0] == "b"  # #2 in one list + #1 in the other beats #1 in only one list


def test_single_list_keeps_order():
    assert [i for i, _ in rrf([["x", "y", "z"]])] == ["x", "y", "z"]


def test_empty_lists():
    assert rrf([[], []]) == []


def test_scores_use_k():
    (_, score), = rrf([["only"]], k=60)
    assert score == 1 / 61


def test_weights_let_the_stronger_list_win():
    # same ranks, but the vector list (weight 1.0) beats keyword list (weight 0.3)
    fused = [i for i, _ in rrf([["vec_top"], ["kw_top"]], weights=[1.0, 0.3])]
    assert fused == ["vec_top", "kw_top"]

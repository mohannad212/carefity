"""The AI-5 gate's arithmetic (prd/03 §5.7): which model ships is decided by these numbers."""

from pathlib import Path

from scripts.eval_fallback import Case, Outcome, report, score


def _case(dish: str, food: str, is_food: bool = True) -> Case:
    return Case(Path("x.jpg"), {dish}, {food}, is_food)


def test_the_gates_are_computed_over_the_right_denominators():
    cases = [_case("scrambled eggs", "egg, whole, cooked, scrambled")] * 18 + [
        _case("shakshuka", "shakshuka"), _case("ramen", "ramen bowl, nfs"),
        _case("laptop", "-", is_food=False)]  # fmt: skip
    outcomes = [Outcome(True, "Scrambled eggs", "Egg, whole, cooked, scrambled", 2000, 50)] * 17 + [
        Outcome(True, "Scrambled eggs", None, 2000, 50),  # named, not resolved
        Outcome(True, "Eggs in tomato", None, 2500, 50),  # wrong name
        Outcome(False, None, None, 6000, 50),  # real food rejected
        Outcome(False, None, None, 1000, 50)]  # fmt: skip
    result = score(cases, outcomes)
    assert result["dish"] == 18 / 20 and result["resolved"] == 17 / 18
    assert result["false_negative"] == 1 / 20
    assert result["passes"] is False  # 5% of real food rejected is over the 1% gate
    assert result["cost_per_photo_usd"] == 50 / 1e6


def test_the_cheapest_passing_model_ships():
    good = {"dish": 0.9, "resolved": 0.95, "false_negative": 0.0, "p95_ms": 3000, "passes": True}
    text = report({"claude-haiku-5-5": {**good, "cost_per_photo_usd": 0.0005},
                   "claude-sonnet-5-5": {**good, "cost_per_photo_usd": 0.01}})  # fmt: skip
    assert "**Ships:** `claude-haiku-5-5`" in text

from efficiency import Options, compare, evaluate


def test_routes():
    direct, single, team, adaptive = compare(Options(cache=True, budget=40))
    assert direct["accepted"] < single["accepted"] < team["accepted"]
    assert team["quality"] == adaptive["quality"] == 1
    assert adaptive["hits"] == 2 and adaptive["units"] < team["units"]
    assert adaptive["per_accepted"] < team["per_accepted"]
    assert adaptive["model_tokens"] == 0 and adaptive["provider_cost"] == 0
    assert evaluate(Options(escalate=True, budget=40))["retries"] > 0
    assert not evaluate(Options())["retries"]
    for budget in range(32):
        for result in compare(Options(escalate=True, budget=budget)):
            assert result["units"] <= budget and result["hits"] == 0
            assert result["accepted"] + result["failures"] == 8

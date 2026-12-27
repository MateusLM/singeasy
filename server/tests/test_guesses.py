import guesses


def test_an_address_waits_and_may_then_try_again(monkeypatch):
    now = 100.0
    monkeypatch.setattr(guesses.time, "monotonic", lambda: now)
    g = guesses.Guesses(most=2, seconds=10)
    g.add("a")
    now += 5
    g.add("a")
    assert g.too_many("a") and not g.too_many("b")
    now += 5  # the first is forgotten
    assert not g.too_many("a")
    now += 5
    assert not g.too_many("a") and not g._wrong  # nothing is kept about it

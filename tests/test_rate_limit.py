from downmusic.rate_limit import SourceRateState


def test_rate_state_disables_blocked_source():
    state = SourceRateState(clock=lambda: 100.0)
    state.block("kw")
    assert state.is_blocked("kw")
    assert not state.is_in_cooldown("kw")
    assert not state.is_available("kw")


def test_rate_state_restores_source_after_cooldown():
    now = [100.0]
    state = SourceRateState(clock=lambda: now[0])
    state.cool_down("kw", seconds=10)
    assert not state.is_blocked("kw")
    assert state.is_in_cooldown("kw")
    assert not state.is_available("kw")
    now[0] = 110.0
    assert not state.is_in_cooldown("kw")
    assert state.is_available("kw")

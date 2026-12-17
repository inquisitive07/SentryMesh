"""Phase 5e: 5 s event averaging, 4-class grouping, abstention (offline helpers + the bridge's display)."""
import numpy as np
import pytest

import phase5e as E
from live_mic_bridge import GroupDisplay


def test_event_average_is_causal_and_per_take():
    P = np.array([[1, 0], [0, 1], [0, 1], [1, 0], [1, 0]], float)
    takes = np.array(["a", "a", "a", "b", "b"])
    S = E.event_average(P, takes, k=2)
    assert np.allclose(S, [[1, 0], [.5, .5], [0, 1], [1, 0], [1, 0]])   # take b does not see take a


def test_event_average_9_windows_and_partial_start():
    P = np.eye(10)[:, :10]
    S = E.event_average(P, np.zeros(10), k=9)
    assert np.allclose(S[0], P[0])                       # first window: itself only
    assert np.allclose(S[9], P[1:10].mean(0))            # last 9 windows only
    assert np.allclose(S.sum(1), 1)


def test_group4_sums_dig_and_cut():
    P = np.array([[0.1, 0.2, 0.3, 0.3, 0.1]])           # noise walk dig cut vehicle
    G = E.group4(P)
    assert np.allclose(G, [[0.1, 0.2, 0.6, 0.1]])
    assert E.GROUPS[G.argmax()] == "tool"                # 5-class argmax would be dig/cut at 0.3


def test_group_codes_match_rcls_groups():
    from train_device import CODES
    for r, code in CODES.items():
        assert E.GROUP_OF[r] == E.GROUP_OF_CODE[code]


def test_abstain_threshold():
    pred, ans = E.abstain(np.array([[0.6, 0.4], [0.59, 0.41], [0.2, 0.8]]))
    assert list(pred) == [0, 0, 1] and list(ans) == [True, False, True]


def test_bridge_group_display():
    classes = ["normal_noise", "walk_run", "digging", "climbing_cutting", "vehicle"]
    d = GroupDisplay(classes, k=3)
    g, c, sure = d(np.array([0.1, 0.1, 0.4, 0.3, 0.1]))
    assert g == "tool" and c == pytest.approx(0.7) and sure
    g, c, sure = d(np.array([0.1, 0.5, 0.1, 0.1, 0.2]))   # mean of 2: person 0.3, tool 0.45
    assert g == "tool" and c == pytest.approx(0.45) and not sure
    assert d.text(g, c, sure).startswith("type unclear")
    d.reset()
    g, c, sure = d(np.array([0.05, 0.8, 0.05, 0.05, 0.05]))
    assert g == "person" and sure

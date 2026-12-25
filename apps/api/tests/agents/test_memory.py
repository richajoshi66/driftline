"""Case memory: structured similarity, its threshold and its tie-break."""

from datetime import datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from driftline.agents.memory import Past, Profile, recall, similarity

CASE = Profile("risk_alert", "SP", "RJ", "furniture", 0.40)
T0 = datetime(2018, 3, 1)


def _past(profile: Profile, hours: int = 0, decision: str = "approve") -> Past:
    return Past(profile, T0 + timedelta(hours=hours), decision, None, ["notify_customer"], "closed")


def test_a_twin_case_scores_the_most_and_says_why() -> None:
    score, why = similarity(CASE, CASE)
    assert score == 7
    assert why == ["same trigger", "same lane", "same category", "risk within 0.00"]


def test_a_shared_destination_counts_only_when_the_lane_differs() -> None:
    other_seller = Profile("breach", "MG", "RJ", "toys", None)
    assert similarity(CASE, other_seller) == (1, ["same destination"])


def test_risk_counts_only_inside_its_band_and_less_the_further_it_is() -> None:
    near = similarity(CASE, Profile("breach", "MG", "BA", "toys", 0.45))
    far = similarity(CASE, Profile("breach", "MG", "BA", "toys", 0.55))
    assert near == (0.5, ["risk within 0.05"])
    assert far == (0, [])


def test_an_unrelated_decision_never_reaches_the_planner_however_little_else_there_is() -> None:
    category_and_risk = Profile("breach", "MG", "BA", "furniture", 0.40)
    assert similarity(CASE, category_and_risk)[0] == 2
    assert recall(CASE, [_past(category_and_risk)]) == []


def test_recall_ranks_by_score_then_by_the_newest_decision() -> None:
    lane = Profile("breach", "SP", "RJ", "toys", None)
    pasts = [
        _past(lane, hours=1, decision="old lane"),
        _past(CASE, hours=0, decision="twin"),
        _past(lane, hours=5, decision="new lane"),
        _past(Profile("risk_alert", "MG", "BA", "toys", None), hours=9, decision="trigger"),
    ]
    found = recall(CASE, pasts, limit=3)
    assert [f["decision"] for f in found] == ["twin", "trigger", "new lane"]
    assert found[0]["why_similar"][0] == "same trigger"


profiles = st.builds(
    Profile,
    st.sampled_from(["risk_alert", "breach"]),
    st.sampled_from(["SP", "MG"]),
    st.sampled_from(["RJ", "BA"]),
    st.sampled_from(["toys", "furniture"]),
    st.one_of(st.none(), st.floats(0, 1)),
)


@given(profiles, profiles)
def test_similarity_is_symmetric_and_bounded(a: Profile, b: Profile) -> None:
    assert similarity(a, b)[0] == similarity(b, a)[0]
    assert 0 <= similarity(a, b)[0] <= 7

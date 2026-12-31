"""The sentences and judgements, on made-up numbers."""

from datetime import UTC, datetime, timedelta

import pytest

from explorer import insights
from explorer.aws.demo import make_queue
from explorer.aws.types import Change, Links, Party, Series

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def series(sent, deleted, waiting=None, oldest=600, minutes=1):
    size = len(sent)
    times = [NOW - timedelta(minutes=minutes * (size - i)) for i in range(size)]
    return Series(times, minutes, sent, deleted, waiting or [None] * size, [oldest] * size)


def slowed_down(at=30):
    return series([40.0] * 60, [40.0] * at + [12.0] * (60 - at))


def lane(queue, found, links=None):
    return insights.build_lanes([queue], {queue.name: found}, {queue.name: links or Links()})[0]


@pytest.mark.parametrize(
    ("waiting", "sent", "deleted", "status"),
    [
        (500, 40, 12, insights.BEHIND),
        (500, 40, 0, insights.STUCK),
        (5, 40, 40, insights.HEALTHY),
        (3, 40, 12, insights.HEALTHY),  # too few waiting to worry about
        (0, 0, 0, insights.QUIET),
    ],
)
def test_status(waiting, sent, deleted, status):
    assert lane(make_queue("q", waiting), series([sent] * 60, [deleted] * 60)).status == status


def test_status_is_unknown_without_measurements():
    [found] = insights.build_lanes([make_queue("q", 9)], {}, {})
    assert found.status == insights.UNKNOWN
    assert found.arriving_text == "Unknown"


def test_failed_queues_are_found_by_settings_not_by_name():
    queues = [make_queue("jobs", dlq="graveyard"), make_queue("graveyard", 4), make_queue("not-a-dlq", 2)]
    assert insights.dead_letter_names(queues) == {"graveyard"}
    lanes = insights.build_lanes(queues, {}, {})
    assert {found.name: found.failed for found in lanes} == {"jobs": 4, "not-a-dlq": 0}


def test_worst_queue_comes_first():
    queues = [make_queue("fine", 5), make_queue("slow", 500), make_queue("dead", 500)]
    found = {
        "fine": series([90.0] * 60, [90.0] * 60),
        "slow": slowed_down(),
        "dead": series([5.0] * 60, [0.0] * 60),
    }
    assert [item.name for item in insights.build_lanes(queues, found, {})] == ["dead", "slow", "fine"]


def test_headline_names_the_problem():
    title, summary = insights.headline([lane(make_queue("image-resize", 860), slowed_down())])
    assert title == "image-resize is falling behind"
    assert summary == "40 messages arrive every minute and only 12 get finished."


@pytest.mark.parametrize(
    ("lanes", "title"),
    [
        ([], "No queues here yet"),
        ([lane(make_queue("q"), series([0.0] * 60, [0.0] * 60))], "All quiet"),
        ([lane(make_queue("q", 2), series([9.0] * 60, [9.0] * 60))], "Everything is moving"),
        ([lane(make_queue("q", 90), series([9.0] * 60, [0.0] * 60))], "q has stopped"),
    ],
)
def test_other_headlines(lanes, title):
    assert insights.headline(lanes)[0] == title


def test_explanation_finds_the_change_that_caused_it():
    readers = Links(readers=[Party("resize-worker", "Lambda function")])
    row = lane(make_queue("image-resize", 860), slowed_down(), readers)
    start = NOW - timedelta(minutes=30)
    cause = Change(start - timedelta(seconds=40), "dana", "UpdateEventSourceMapping", "resize-worker")
    unrelated = Change(start - timedelta(seconds=10), "sam", "UpdateFunctionCode", "other-worker")
    too_early = Change(start - timedelta(hours=2), "lee", "UpdateFunctionCode", "resize-worker")
    why = insights.explain(row, slowed_down(), [unrelated, cause, too_early], NOW)
    assert why.cause == cause
    assert "finished 40 a minute until 30 minutes ago" in why.see
    assert "Ask dana" in why.do


def test_explanation_does_not_guess_a_cause():
    row = lane(make_queue("image-resize", 860), slowed_down())
    assert insights.explain(row, slowed_down(), [], NOW).cause is None


def test_a_day_of_measurements_becomes_events():
    queue = make_queue("jobs", dlq="jobs-failed")
    pace = series([200.0] * 40, [200.0] * 20 + [50.0] * 10 + [200.0] * 10, minutes=5)
    failed = series([0.0] * 40, [0.0] * 40, [0.0] * 20 + [2.0] * 5 + [5.0] * 15, minutes=5)
    events = insights.metric_events([queue, make_queue("jobs-failed", 5)], {"jobs": pace, "jobs-failed": failed})
    assert [event.what for event in events] == [
        "jobs started falling behind",
        "jobs caught up",
        "5 messages failed in jobs",
    ]
    assert [event.problem for event in events] == [True, False, True]


def test_one_odd_measurement_is_not_an_event():
    pace = series([200.0] * 40, [200.0] * 20 + [50.0] + [200.0] * 19, minutes=5)
    assert insights.metric_events([make_queue("jobs")], {"jobs": pace}) == []


def test_changes_to_unrelated_functions_are_left_out():
    changes = [Change(NOW, "dana", "UpdateFunctionCode", name) for name in ("worker", "website")]
    events = insights.change_events(changes, {"worker": ["jobs"]})
    assert [event.what for event in events] == ["dana deployed new code to worker"]
    assert events[0].more == "Affects jobs"


@pytest.mark.parametrize(
    ("seconds", "words"),
    [(0, "0 seconds"), (1, "1 second"), (60, "1 minute"), (90, "1.5 minutes"), (120, "2 minutes"), (345600, "4 days")],
)
def test_duration(seconds, words):
    assert insights.duration(seconds) == words


def test_chart_shades_the_gap_only_when_late():
    assert insights.draw(slowed_down(), late=True).gap
    assert insights.draw(slowed_down(), late=False).gap == ""

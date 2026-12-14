from apps.core.tasks import ping


def test_ping_returns_pong():
    # Calling the task directly runs it in-process, without a broker.
    assert ping() == "pong"

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app import billing_consumer

pytestmark = pytest.mark.unit
ORDER = {"user_id": 1, "number_of_items": 2, "total_amount": 30}


@pytest.fixture
def session(monkeypatch):
    session = Mock()
    monkeypatch.setattr(billing_consumer, "db", SimpleNamespace(session=session))
    return session


def test_saves_order_before_acknowledging(session):
    events = Mock()
    events.attach_mock(session.commit, "commit")
    channel = Mock()
    events.attach_mock(channel.basic_ack, "ack")
    billing_consumer.callback(channel, SimpleNamespace(delivery_tag=7), None, json.dumps(ORDER).encode())
    order = session.add.call_args.args[0]
    assert order.user_id == 1
    assert order.number_of_items == 2
    assert order.total_amount == 30
    assert [call[0] for call in events.mock_calls] == ["commit", "ack"]
    channel.basic_ack.assert_called_once_with(delivery_tag=7)
    channel.basic_nack.assert_not_called()


@pytest.mark.parametrize("body", [
    b"{", b"null", b"[]", b"{}", b'"text"',
    json.dumps({**ORDER, "user_id": None}).encode(),
    json.dumps({**ORDER, "number_of_items": "bad"}).encode(),
    json.dumps({**ORDER, "total_amount": []}).encode(),
])
def test_invalid_message_is_rejected_without_requeue(session, body):
    channel = Mock()
    billing_consumer.callback(channel, SimpleNamespace(delivery_tag=7), None, body)
    channel.basic_nack.assert_called_once_with(delivery_tag=7, requeue=False)
    channel.basic_ack.assert_not_called()
    session.add.assert_not_called()
    session.commit.assert_not_called()


def test_database_failure_rolls_back_and_requeues(session):
    session.commit.side_effect = SQLAlchemyError("test database failure")
    channel = Mock()
    billing_consumer.callback(channel, SimpleNamespace(delivery_tag=7), None, json.dumps(ORDER).encode())
    session.rollback.assert_called_once()
    channel.basic_nack.assert_called_once_with(delivery_tag=7, requeue=True)
    channel.basic_ack.assert_not_called()


def test_consumer_reconnects_after_connection_failure(app, monkeypatch):
    consume_once = Mock(
        side_effect=[billing_consumer.pika.exceptions.AMQPConnectionError(), None]
    )
    sleep = Mock()
    monkeypatch.setattr(billing_consumer, "_consume_once", consume_once)
    monkeypatch.setattr(billing_consumer.time, "sleep", sleep)

    billing_consumer.start_consuming(app, retry_delay=0.01, max_attempts=2)

    assert consume_once.call_count == 2
    sleep.assert_called_once_with(0.01)


def test_consumer_stops_after_configured_attempts(app, monkeypatch):
    consume_once = Mock(
        side_effect=billing_consumer.pika.exceptions.AMQPConnectionError()
    )
    sleep = Mock()
    monkeypatch.setattr(billing_consumer, "_consume_once", consume_once)
    monkeypatch.setattr(billing_consumer.time, "sleep", sleep)

    billing_consumer.start_consuming(app, retry_delay=0.01, max_attempts=2)

    assert consume_once.call_count == 2
    sleep.assert_called_once_with(0.01)

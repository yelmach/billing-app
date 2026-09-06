import json
import os
import subprocess
import sys
import time

import pika
import pytest

from app.database import Order, db

pytestmark = pytest.mark.integration


def test_consumer_rejects_bad_message_then_persists_valid_order(database_app, broker, tmp_path):
    settings, channel = broker
    # Run the real consumer in a process so a failure cannot leave a hanging test thread.
    environment = os.environ.copy()
    environment["TEST_WORKER_CONFIG"] = json.dumps({
        "SQLALCHEMY_DATABASE_URI": database_app.config["SQLALCHEMY_DATABASE_URI"],
        "SQLALCHEMY_ENGINE_OPTIONS": database_app.config["SQLALCHEMY_ENGINE_OPTIONS"],
        **settings,
    })
    # Stop after both deliveries, after the real callback has acknowledged/rejected them.
    command = """
import json, os
from app import create_app, billing_consumer

original_callback = billing_consumer.callback
remaining = 2
def consume_two(ch, method, properties, body):
    global remaining
    original_callback(ch, method, properties, body)
    remaining -= 1
    if remaining == 0:
        ch.stop_consuming()

billing_consumer.callback = consume_two
billing_consumer.start_consuming(create_app(json.loads(os.environ['TEST_WORKER_CONFIG'])))
"""
    with (tmp_path / "consumer.log").open("w+") as log:
        worker = subprocess.Popen([sys.executable, "-u", "-c", command], env=environment, stdout=log, stderr=log)
        try:
            # A poison message must not prevent the following valid message from being processed.
            channel.basic_publish(exchange="", routing_key=settings["RABBITMQ_QUEUE"], body=b"null")
            order = {"user_id": 42, "number_of_items": 2, "total_amount": 30}
            channel.basic_publish(
                exchange="", routing_key=settings["RABBITMQ_QUEUE"], body=json.dumps(order),
                properties=pika.BasicProperties(delivery_mode=2),
            )
            assert worker.wait(timeout=15) == 0, "Billing consumer failed to process the messages"
            with database_app.app_context():
                rows = db.session.execute(db.select(Order)).scalars().all()
                assert len(rows) == 1
                assert {key: rows[0].to_dict()[key] for key in order} == order
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=5)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=5)
            log.seek(0)
            print(log.read())

    # Stopping the worker would requeue an unacknowledged message.
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        state = channel.queue_declare(queue=settings["RABBITMQ_QUEUE"], passive=True).method
        if state.consumer_count == 0:
            assert state.message_count == 0
            break
        time.sleep(0.1)
    else:
        pytest.fail("RabbitMQ did not release the stopped consumer within 5 seconds")

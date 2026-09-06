import pika
import json
import time
from sqlalchemy.exc import SQLAlchemyError
from .database import db, Order


def callback(ch, method, properties, body):
    try:
        payload = json.loads(body)

        order = Order(
            user_id=int(payload["user_id"]),
            number_of_items=int(payload["number_of_items"]),
            total_amount=int(payload["total_amount"]),
        )

        db.session.add(order)
        db.session.commit()
        ch.basic_ack(delivery_tag=method.delivery_tag)

    except (json.JSONDecodeError, KeyError, TypeError, ValueError, OverflowError):
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

    except SQLAlchemyError:
        db.session.rollback()
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)


def _consume_once(app):
    credentials = pika.PlainCredentials(
        app.config["RABBITMQ_USER"],
        app.config["RABBITMQ_PASSWORD"],
    )
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            host=app.config["RABBITMQ_HOST"],
            port=app.config["RABBITMQ_PORT"],
            credentials=credentials,
            socket_timeout=5,
            stack_timeout=10,
            blocked_connection_timeout=5,
        )
    )
    try:
        channel = connection.channel()
        channel.queue_declare(queue=app.config["RABBITMQ_QUEUE"], durable=True)

        def ctx_callback(ch, method, properties, body):
            with app.app_context():
                callback(ch, method, properties, body)

        channel.basic_qos(prefetch_count=1)
        channel.basic_consume(
            queue=app.config["RABBITMQ_QUEUE"], on_message_callback=ctx_callback
        )
        channel.start_consuming()
    finally:
        if connection.is_open:
            connection.close()


def start_consuming(app, retry_delay=5, max_attempts=None):
    """Consume messages, reconnecting when RabbitMQ is temporarily unavailable."""
    attempt = 0
    while max_attempts is None or attempt < max_attempts:
        attempt += 1
        try:
            _consume_once(app)
            return
        except (pika.exceptions.AMQPError, OSError) as error:
            app.logger.warning("RabbitMQ consumer disconnected: %s", error)
            if max_attempts is not None and attempt >= max_attempts:
                return
            time.sleep(retry_delay)

from flask import Flask, jsonify
from .config import Config
from .database import db

def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config is not None:
        app.config.update(test_config)

    db.init_app(app)

    @app.get("/health")
    def healthcheck():
        return jsonify(status="ok"), 200

    if app.config.get("AUTO_CREATE_TABLES", True):
        with app.app_context():
            db.create_all()

    return app

"""The worker and beat processes start here; the app itself is in `celery_app.py`.

celery -A apply_pipeline.entrypoints.worker worker --loglevel=INFO     # Docker
celery -A apply_pipeline.entrypoints.worker worker --pool=solo         # Windows
celery -A apply_pipeline.entrypoints.worker beat                       # the schedule
"""

from celery.signals import setup_logging

from apply_pipeline.config import get_settings
from apply_pipeline.entrypoints.celery_app import activate, create_app
from apply_pipeline.logs import configure_logging


@setup_logging.connect
def _configure_logging(**_: object) -> None:
    # Connecting to this signal stops Celery from setting up its own log format, so
    # its lines and ours are the same JSON.
    configure_logging(get_settings().log_level)


app = create_app(get_settings())
activate(app)

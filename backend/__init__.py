# This ensures Celery starts when Django starts
from backend.celery import app as celery_app
__all__ = ('celery_app',)


    
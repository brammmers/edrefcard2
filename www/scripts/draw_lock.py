"""One drawing at a time in each worker.

A gunicorn worker answers several requests at once (threads), so that a visitor on a slow
line downloading an image no longer keeps everybody else waiting. Drawing a card or a PDF
takes hundreds of megabytes, and PyMuPDF does not support threads: those parts of a request
hold this lock, the rest does not. Reentrant: a drawing may call another one.
"""
import threading

DRAW_LOCK = threading.RLock()

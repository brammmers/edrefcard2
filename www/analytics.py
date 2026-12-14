"""Audience measurement with Umami (https://umami.is), off by default.

A site turns it on with three environment variables, all required:

    UMAMI_SCRIPT_URL   the tracker script of its Umami instance (https only)
    UMAMI_WEBSITE_ID   the website id that instance gave the site
    UMAMI_DOMAINS      the production host names, comma-separated: the tracker
                       sends nothing from any other host (a staging copy, a
                       local run), even when the variables are set there too

Umami sets no cookie and keeps no IP address. The admin pages never load it.
Pages add events with data-umami-event attributes, or with umami_track() of
_umami.html for an event a page reports on its own (a card just generated).
"""
import os
from urllib.parse import urlparse

from flask import request


def umami_config():
    """{'script', 'website_id', 'domains', 'origin'}, or None when Umami is off."""
    script = os.environ.get('UMAMI_SCRIPT_URL', '').strip()
    website_id = os.environ.get('UMAMI_WEBSITE_ID', '').strip()
    domains = ','.join(d.strip() for d in os.environ.get('UMAMI_DOMAINS', '').split(',') if d.strip())
    parsed = urlparse(script)
    if not (website_id and domains and parsed.scheme == 'https' and parsed.netloc):
        return None
    return {'script': script, 'website_id': website_id, 'domains': domains,
            'origin': f'https://{parsed.netloc}'}


def page_config():
    """The settings for the page being served: none on the admin pages."""
    config = umami_config()
    if config is None or request.blueprint == 'admin' or request.path.startswith('/admin'):
        return None
    return config


def csp_origin():
    """The origin the Content-Security-Policy must allow for scripts and their
    beacons, or None when Umami is off."""
    config = umami_config()
    return config['origin'] if config else None


def register(app):
    @app.context_processor
    def inject_umami():
        return {'umami': page_config()}

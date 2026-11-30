import logging

APP_NAME = 'ec2-quicklook'

# Same logger object as Chalice's app.log, importable without importing app.py
logger = logging.getLogger(APP_NAME)

"""נטו: event-sourced investment ledger and its net-of-everything performance engine.

Imports pandas / numpy, so nothing outside a request handler or a cron job
imports these modules (the app must start without loading them).
"""

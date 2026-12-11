"""Cross-dataset integration checks (open_payments + hc_incidents + device_cyber + hub, and the existing KGs).

Entry point: ``scripts/integration_check.sh`` (VM). Pure checking logic lives in importable modules so
``tests/integration/`` can run it on small fixtures in CI.
"""

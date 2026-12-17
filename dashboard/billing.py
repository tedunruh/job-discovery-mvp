"""SC-90: payments are built switched off. Scout is free this sprint: everyone is on the early-access plan, no payment
provider is connected and no card details ever reach Scout. Any future payment page goes behind payments_required,
which answers 404 while the switch (config.payments_enabled) is off. tests/test_plans.py fails if a route with pay,
billing, checkout or plan in its path is not behind it."""
from functools import wraps

from flask import abort

import config


def payments_required(view):
    @wraps(view)
    def guarded(*args, **kwargs):
        if not config.payments_enabled():
            abort(404)
        return view(*args, **kwargs)

    guarded.payments_guarded = True
    return guarded

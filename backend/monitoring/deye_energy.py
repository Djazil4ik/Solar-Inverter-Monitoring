"""Read-only Deye statistics. The device resets later than local midnight."""
from django.db.models import Aggregate, F, FloatField, Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce, TruncDate

STRING = 'deye_sun-5k-g05p1-eu-am2'
HYBRID = 'deye_sun-6k-sg05lp1-eu'


def _metric(name):
    return Cast(KeyTextTransform(name, 'raw_metrics'), FloatField())


def _last_valid(alias, limit):
    # TimescaleDB last(value, time) keeps real zeros and skips missing values
    # independently, including samples with just one invalid register.
    return Aggregate(
        F(alias), 'timestamp', function='last', output_field=FloatField(),
        filter=Q(**{f'{alias}__gte': 0, f'{alias}__lt': limit}),
    )


def daily_rows(history, model):
    # Legacy 6K register 60 was unsigned in storage. Its negative readings
    # (-1, -2, ...) occupy the upper half of the 16-bit range at scale 0.1.
    production_limit = 32768 / 10 if model == HYBRID else 65535 / 10
    export_limit = 65535 / 100 if model == STRING else 65535 / 10
    return (
        history.annotate(day=TruncDate('timestamp'))
        .alias(
            # The model column defaults to 0 for an absent register. Read
            # the original sample instead so that missing != a real reset.
            pv_kwh=_metric('daily_production'),
            buy_kwh=_metric('daily_import'),
            sell_kwh=_metric('daily_export'),
            # Old 6K rows stored daily register 84 under a lifetime name.
            use_kwh=Coalesce(_metric('daily_consumption'), _metric('total_consumption_energy')),
        )
        .values('day')
        .annotate(
            production=_last_valid('pv_kwh', production_limit),
            imported=_last_valid('buy_kwh', 65535 / 10),
            exported=_last_valid('sell_kwh', export_limit),
            consumption=_last_valid('use_kwh', 65535 / 10),
        )
        .order_by('-day')
    )

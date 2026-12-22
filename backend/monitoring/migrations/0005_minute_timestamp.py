from django.db import migrations, models
from django.utils import timezone


class Migration(migrations.Migration):
    dependencies = [('monitoring', '0004_timescaledb_compression')]
    operations = [
        migrations.AlterField(
            model_name='inverterdata',
            name='timestamp',
            field=models.DateTimeField(default=timezone.now, editable=False),
        ),
    ]

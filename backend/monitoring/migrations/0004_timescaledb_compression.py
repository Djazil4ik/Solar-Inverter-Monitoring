# monitoring/migrations/0004_timescaledb_compression.py
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('monitoring', '0003_inverterdata_raw_metrics'),
    ]

    operations = [
        # 1. Включаем compression и задаем сегментацию по инвертору
        migrations.RunSQL(
            sql="""
                ALTER TABLE monitoring_inverterdata SET (
                    timescaledb.compress,
                    timescaledb.compress_segmentby = 'inverter_id',
                    timescaledb.compress_orderby = 'timestamp DESC'
                );
            """,
            reverse_sql="""
                ALTER TABLE monitoring_inverterdata SET (
                    timescaledb.compress = false
                );
            """,
        ),
        # 2. Автоматическое сжатие чанков старше 2 дней
        migrations.RunSQL(
            sql="""
                SELECT add_compression_policy('monitoring_inverterdata', INTERVAL '2 days', if_not_exists => true);
            """,
            reverse_sql="""
                SELECT remove_compression_policy('monitoring_inverterdata', if_exists => true);
            """,
        ),
    ]

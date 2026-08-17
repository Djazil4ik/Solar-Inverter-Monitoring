# monitoring/migrations/0002_timescaledb_hypertable.py
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('monitoring', '0001_initial'),
    ]

    operations = [
        migrations.RunSQL(
            sql="CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;",
            reverse_sql="",
        ),

        # TimescaleDB не может создать гипертаблицу если есть PRIMARY KEY
        # без колонки партиционирования (timestamp).
        # Решение: заменить PK (id) на составной (id, timestamp).
        migrations.RunSQL(
            sql="""
                ALTER TABLE monitoring_inverterdata
                    DROP CONSTRAINT monitoring_inverterdata_pkey;

                ALTER TABLE monitoring_inverterdata
                    ADD PRIMARY KEY (id, timestamp);
            """,
            reverse_sql="""
                ALTER TABLE monitoring_inverterdata
                    DROP CONSTRAINT monitoring_inverterdata_pkey;

                ALTER TABLE monitoring_inverterdata
                    ADD PRIMARY KEY (id);
            """,
        ),

        # Убираем Django-индекс — TimescaleDB строит свои chunk-индексы
        migrations.RunSQL(
            sql="""
                DROP INDEX IF EXISTS monitoring_inverterdata_inverter_id_timestamp_idx;
            """,
            reverse_sql="""
                CREATE INDEX monitoring_inverterdata_inverter_id_timestamp_idx
                ON monitoring_inverterdata (inverter_id, timestamp DESC);
            """,
        ),

        # Конвертируем в гипертаблицу, chunk = 1 день (данные каждые 10 сек)
        migrations.RunSQL(
            sql="""
                SELECT create_hypertable(
                    'monitoring_inverterdata',
                    'timestamp',
                    chunk_time_interval => INTERVAL '1 day',
                    if_not_exists => TRUE
                );
            """,
            reverse_sql="",
        ),

        # Восстанавливаем индекс по inverter_id + timestamp для быстрых запросов
        migrations.RunSQL(
            sql="""
                CREATE INDEX IF NOT EXISTS monitoring_inverterdata_inverter_timestamp_idx
                ON monitoring_inverterdata (inverter_id, timestamp DESC);
            """,
            reverse_sql="""
                DROP INDEX IF EXISTS monitoring_inverterdata_inverter_timestamp_idx;
            """,
        ),
    ]

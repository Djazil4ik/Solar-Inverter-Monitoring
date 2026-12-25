#monitoring/models.py
from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User

class Inverter(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=100)
    serial_number = models.CharField(max_length=50, unique=True)
    ip_address = models.GenericIPAddressField()
    port = models.IntegerField(default=8899)
    modbus_id = models.IntegerField(default=1)
    config_name = models.CharField(max_length=50, default="default_config", help_text="Name of the YAML configuration file with register mappings (without .yaml extension)")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} [{self.config_name}] - {self.serial_number}"


class DahEnergyState(models.Model):
    """Last accepted sample, independent of minute flushes and Redis TTL."""
    inverter = models.OneToOneField(Inverter, on_delete=models.CASCADE)
    timestamp = models.DateTimeField()
    counters = models.JSONField()
    totals = models.JSONField()
    quality = models.CharField(max_length=12)


class InverterData(models.Model):
    inverter = models.ForeignKey(Inverter, on_delete=models.CASCADE)
    timestamp = models.DateTimeField(default=timezone.now, editable=False)
    
    # PV
    pv_total_power = models.FloatField(default=0)  # W
    daily_production = models.FloatField(default=0)  # kW·h
    
    # Battery
    battery_soc = models.FloatField(default=0)  # %
    battery_power = models.FloatField(default=0)  # W
    
    # Grid
    grid_power = models.FloatField(default=0)  # W (negative = export)
    
    # Load
    load_power = models.FloatField(default=0)  # W
    raw_metrics = models.JSONField(default=dict, blank=True)
    
    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['inverter', '-timestamp']),
        ]

class EnergyStats(models.Model):
    inverter = models.ForeignKey(Inverter, on_delete=models.CASCADE)
    date = models.DateField()
    
    total_production = models.FloatField(default=0)  # kW·h
    total_consumption = models.FloatField(default=0)  # kW·h
    total_export = models.FloatField(default=0)  # kW·h
    total_import = models.FloatField(default=0)  # kW·h
    
    revenue = models.DecimalField(max_digits=10, decimal_places=2, default=0) #type: ignore
    
    class Meta:
        unique_together = ['inverter', 'date']
        ordering = ['-date']

class DiagnosticEvent(models.Model):
    # A recovery points to exactly one opening. An unpaired opening is active.
    inverter = models.ForeignKey(Inverter, on_delete=models.CASCADE)
    source = models.CharField(max_length=48)
    bit = models.PositiveSmallIntegerField()
    observed_at = models.DateTimeField()
    opening = models.OneToOneField('self', null=True, blank=True, on_delete=models.CASCADE,
                                   related_name='recovery')
    telegram_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-id']
        indexes = [
            models.Index(fields=['inverter', '-id'], name='diag_inverter_recent'),
            models.Index(fields=['id'], condition=models.Q(telegram_sent_at__isnull=True),
                         name='diag_telegram_pending'),
        ]


class TelegramLink(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()


class TelegramSubscription(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    telegram_id = models.PositiveBigIntegerField(unique=True)
    linked_at = models.DateTimeField(auto_now_add=True)
    notify_fault = models.BooleanField(default=True)
    notify_warning = models.BooleanField(default=True)
    notify_recovery = models.BooleanField(default=True)

    def accepts(self, severity, recovered):
        enabled = self.notify_warning if severity == 'warning' else self.notify_fault
        return enabled and (not recovered or self.notify_recovery)


class TelegramDelivery(models.Model):
    event = models.ForeignKey(DiagnosticEvent, on_delete=models.CASCADE)
    subscription = models.ForeignKey(TelegramSubscription, on_delete=models.CASCADE)
    snapshot = models.JSONField(default=dict)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True)
    cancelled = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['event', 'subscription'], name='telegram_once_per_recipient'),
        ]
        indexes = [
            models.Index(fields=['next_attempt'], condition=models.Q(sent_at__isnull=True, cancelled=False),
                         name='telegram_due'),
        ]

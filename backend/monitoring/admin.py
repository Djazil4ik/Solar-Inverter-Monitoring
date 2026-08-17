# monitoring/admin.py
from django.contrib import admin
from .models import Inverter, InverterData, EnergyStats


@admin.register(Inverter)
class InverterAdmin(admin.ModelAdmin):
    list_display = ['name', 'config_name', 'serial_number',
                    'ip_address', 'port', 'is_active', 'user', 'created_at']
    list_filter = ['is_active', 'config_name', 'user']
    search_fields = ['name', 'serial_number', 'ip_address']
    readonly_fields = ['created_at']

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'name', 'serial_number')
        }),
        ('Сетевые параметры', {
            'fields': ('ip_address', 'port', 'modbus_id')
        }),
        ('Конфигурация', {
            'fields': ('config_name',),
            'description': 'Имя YAML-файла из monitoring/configs/ (без расширения)'
        }),
        ('Статус', {
            'fields': ('is_active', 'created_at')
        }),
    )

    ordering = ['-created_at']


@admin.register(InverterData)
class InverterDataAdmin(admin.ModelAdmin):
    list_display = ['inverter', 'timestamp', 'pv_total_power',
                    'battery_soc', 'battery_power', 'grid_power', 'load_power']
    list_filter = ['inverter']
    search_fields = ['inverter__name', 'inverter__serial_number']
    readonly_fields = ['inverter', 'timestamp', 'pv_total_power', 'daily_production',
                       'battery_soc', 'battery_power', 'grid_power', 'load_power']
    date_hierarchy = 'timestamp'

    fieldsets = (
        ('Инвертор и время', {
            'fields': ('inverter', 'timestamp')
        }),
        ('Солнечные панели', {
            'fields': ('pv_total_power', 'daily_production'),
        }),
        ('Батарея', {
            'fields': ('battery_soc', 'battery_power'),
        }),
        ('Сеть', {
            'fields': ('grid_power',),
        }),
        ('Нагрузка', {
            'fields': ('load_power',),
        }),
    )

    ordering = ['-timestamp']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(EnergyStats)
class EnergyStatsAdmin(admin.ModelAdmin):
    list_display = ['inverter', 'date', 'total_production',
                    'total_consumption', 'total_export', 'total_import', 'revenue']
    list_filter = ['inverter', 'date']
    search_fields = ['inverter__name', 'inverter__serial_number']
    readonly_fields = ['date']
    date_hierarchy = 'date'

    fieldsets = (
        ('Инвертор и дата', {
            'fields': ('inverter', 'date')
        }),
        ('Энергетика', {
            'fields': ('total_production', 'total_consumption', 'total_export', 'total_import')
        }),
        ('Финансы', {
            'fields': ('revenue',)
        }),
    )

    ordering = ['-date']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

from rest_framework import serializers
from .models import Inverter, InverterData, EnergyStats

class InverterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Inverter
        fields = '__all__'
        read_only_fields = ['user']

class InverterDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = InverterData
        fields = '__all__'

class EnergyStatsSerializer(serializers.ModelSerializer):
    class Meta:
        model = EnergyStats
        fields = '__all__'
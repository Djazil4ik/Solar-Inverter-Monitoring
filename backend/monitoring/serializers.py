from rest_framework import serializers
from .models import Inverter, InverterData

class InverterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Inverter
        fields = '__all__'
        read_only_fields = ['user']

class InverterDataSerializer(serializers.ModelSerializer):
    class Meta:
        model = InverterData
        fields = '__all__'

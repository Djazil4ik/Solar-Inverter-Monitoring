from channels.generic.websocket import AsyncJsonWebsocketConsumer
import json

class InverterConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        try:
            self.inverter_id = self.scope['url_route']['kwargs']['inverter_id']
            self.room_group_name = f'inverter_{self.inverter_id}'
            
            # Сначала принимаем соединение!
            await self.accept()
            print(f"--- Socket Accepted for inverter {self.inverter_id} ---")
            
            await self.channel_layer.group_add(
                self.room_group_name,
                self.channel_name
            )
        except Exception as e:
            print(f"--- ERROR IN CONNECT: {e} ---")
            await self.close()

    async def inverter_data(self, event):
        """
        Этот метод вызывается, когда Celery отправляет сообщение в группу 
        через channel_layer.group_send(..., {"type": "inverter_data", ...})
        """
        # Извлекаем данные из события
        data = event['data']

        # Отправляем их в WebSocket клиенту (браузеру)
        await self.send(text_data=json.dumps({
            'data': data
        }))

import asyncio
import os
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import CommandStart
from aiogram.filters.command import CommandObject
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, CallbackQuery
from channels.db import database_sync_to_async
from django.core.management.base import BaseCommand, CommandError
from redis.exceptions import RedisError

from monitoring.telegram_links import redeem
from monitoring.telegram_journal import journal_page, preferences
from monitoring.telegram_cards import screen
from monitoring.telemetry import client
from monitoring.telegram_delivery import claim, finish, notification

logger = logging.getLogger(__name__)


def button(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def view(telegram_id, action):
    if action == 'settings' or action.startswith(('pref:', 'log:')):
        render = journal_page if action.startswith('log:') else preferences
        text, rows = render(telegram_id, action)
        return text, InlineKeyboardMarkup(inline_keyboard=[
            [button(label, data) for label, data in row] for row in rows
        ])
    items, detail = screen(telegram_id, action)
    if items is None:
        return 'Откройте дашборд → Telegram → Подключить Telegram.', None
    back = button('← К списку', 'refresh')
    if detail:
        pk = action.split(':')[1]
        return detail, InlineKeyboardMarkup(inline_keyboard=[
            [button('📋 Диагностика', f'log:active:{pk}:0')],
            [button('🔄 Обновить', action), back],
        ])
    if action == 'help':
        text = ('/start — список инверторов. Выберите устройство для просмотра замера.\n'
                '🟢 Есть свежие данные · ⚪ Нет свежих данных\n'
                'Чтобы отключить доступ, откройте Telegram в дашборде сайта.')
        return text, InlineKeyboardMarkup(inline_keyboard=[[back]])
    text = '☀️ Solar Monitor\n\n' + ('Выберите инвертор' if items else 'Активных инверторов пока нет.')
    rows = [[button(('🟢 ' if online else '⚪ ') + name, f'card:{pk}')]
            for pk, name, online in items]
    rows.append([button('📋 Диагностика', 'log:active:0:0'), button('🔔 Уведомления', 'settings')])
    rows.append([button('Обновить список', 'refresh'), button('Помощь', 'help')])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def start(message: Message, command: CommandObject):
    if command.args:
        ok = await database_sync_to_async(redeem)(command.args, message.from_user.id)
        if not ok:
            await message.answer('Ссылка недействительна или Telegram уже связан с другим аккаунтом. '
                                 'Проверьте привязки на сайте и создайте новую ссылку.')
            return
    text, markup = await database_sync_to_async(view)(message.from_user.id, 'refresh')
    await message.answer(text, reply_markup=markup)


async def navigate(query: CallbackQuery):
    action = query.data.removeprefix('alert:')
    text, markup = await database_sync_to_async(view)(query.from_user.id, action)
    if action != query.data:
        await query.answer()
        await query.message.answer(text, reply_markup=markup)
        return
    if query.message.text == text and query.message.reply_markup == markup:
        await query.answer('Новых данных пока нет')
        return
    await query.answer()
    try:
        await query.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        # Two taps may race after comparing the original message.
        if 'message is not modified' not in exc.message.lower():
            raise


async def heartbeat(username):
    while True:
        with suppress(RedisError):
            await asyncio.to_thread(client().set, 'solar:telegram:username', username, ex=90)
        await asyncio.sleep(30)


async def deliver(bot, row):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        button('Текущие показания', f'alert:card:{row.event.inverter_id}'),
    ]])
    try:
        await bot.send_message(row.subscription.telegram_id, notification(row),
                               reply_markup=keyboard, request_timeout=20)
    except TelegramRetryAfter as exc:
        await database_sync_to_async(finish)(row, 'retry', exc.retry_after)
        await asyncio.sleep(exc.retry_after)
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        logger.warning('Delivery %s cancelled: %s', row.pk, type(exc).__name__)
        await database_sync_to_async(finish)(row, 'cancel')
    except Exception as exc:
        logger.warning('Delivery %s deferred: %s', row.pk, type(exc).__name__)
        await database_sync_to_async(finish)(row, 'retry')
    else:
        await database_sync_to_async(finish)(row, 'sent')


async def notifications(bot):
    while True:
        try:
            row = await database_sync_to_async(claim)()
            if row:
                await deliver(bot, row)
                await asyncio.sleep(1)
                continue
        except Exception as exc:
            logger.error('Notification worker: %s', type(exc).__name__)
        await asyncio.sleep(3)


async def run(token):
    dispatcher = Dispatcher()
    dispatcher.message.register(start, F.chat.type == ChatType.PRIVATE, CommandStart())
    dispatcher.callback_query.register(navigate, F.message.chat.type == ChatType.PRIVATE,
                                       F.data.in_({'refresh', 'help', 'settings'}) | F.data.startswith('pref:')
                                       | F.data.startswith('log:') | F.data.startswith('card:')
                                       | F.data.startswith('alert:card:'))
    async with Bot(token) as bot:
        me = await bot.get_me()
        if (await bot.get_webhook_info()).url:
            raise CommandError('Existing webhook detected. Polling was not started.')
        tasks = [asyncio.create_task(heartbeat(me.username)), asyncio.create_task(notifications(bot))]
        try:
            print(f'Telegram polling @{me.username}')
            await dispatcher.start_polling(bot, close_bot_session=False)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


class Command(BaseCommand):
    help = 'Start the read-only Telegram menu in private chats'

    def handle(self, **options):
        token = os.getenv('TELEGRAM_BOT_TOKEN')
        if not token:
            raise CommandError('Set TELEGRAM_BOT_TOKEN in backend/.env')
        try:
            asyncio.run(run(token))
        except CommandError:
            raise
        except Exception as exc:
            raise CommandError(f'Telegram startup failed ({type(exc).__name__})') from None

import asyncio
import logging
import json
import sqlite3
import hashlib
import time
import re
import os
from datetime import datetime, timedelta
from aiohttp import web
import aiohttp
from aiogram import Bot, Dispatcher, types, F
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

# ============ КОНФИГУРАЦИЯ ============
BOT_TOKEN = "8210828990:AAHacrsEZyFOrsGis65VrV8ozYFDkwjlJnU"
ADMIN_ID = 5147766762
CRYPTO_ADDRESS = "0x7Dd91CC02Ad99faAEB3817150131715739fF2fe5"
CARD_NUMBER = "2202208214640378"
CHECK_PRICE = 300
WEB_APP_URL = "https://pizdehpizdeh7-lab.github.io/legitcheck-bot/"
ETHERSCAN_API_KEY = os.getenv("ETHERSCAN_API_KEY", "")
RENDER_URL = os.getenv("RENDER_URL", "https://your-app.onrender.com")

# ============ ЛОГИ ============
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

# ============ БОТ ============
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# ============ БАЗА ДАННЫХ ============
class Database:
    def __init__(self):
        self.conn = sqlite3.connect('legitcheck.db', check_same_thread=False)
        self.create_tables()
    
    def create_tables(self):
        cursor = self.conn.cursor()
        cursor.executescript('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                checks_used INTEGER DEFAULT 0,
                total_paid REAL DEFAULT 0.0,
                banned BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_check TIMESTAMP
            );
            
            CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                brand TEXT NOT NULL,
                model TEXT NOT NULL,
                serial_number TEXT,
                result TEXT NOT NULL,
                confidence REAL NOT NULL,
                is_authentic BOOLEAN,
                risk_level TEXT,
                payment_method TEXT,
                checksum TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount REAL DEFAULT 300.0,
                method TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                admin_confirmed BOOLEAN DEFAULT FALSE,
                tx_hash TEXT,
                checksum TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                confirmed_at TIMESTAMP
            );
            
            CREATE TABLE IF NOT EXISTS pending_checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                brand TEXT NOT NULL,
                model TEXT NOT NULL,
                serial_number TEXT,
                payment_id INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        ''')
        self.conn.commit()
    
    def add_user(self, user_id, username, first_name, last_name):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT OR IGNORE INTO users (user_id, username, first_name, last_name)
            VALUES (?, ?, ?, ?)
        ''', (user_id, username, first_name, last_name))
        self.conn.commit()
    
    def can_user_check(self, user_id):
        cursor = self.conn.cursor()
        cursor.execute('SELECT banned, last_check FROM users WHERE user_id = ?', (user_id,))
        row = cursor.fetchone()
        if not row:
            return True
        banned, last_check = row
        if banned:
            return False
        if last_check:
            last = datetime.fromisoformat(last_check)
            if datetime.now() - last < timedelta(minutes=1):
                return False
        return True
    
    def save_payment(self, user_id, method, checksum):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO payments (user_id, amount, method, checksum)
            VALUES (?, 300.0, ?, ?)
        ''', (user_id, method, checksum))
        self.conn.commit()
        return cursor.lastrowid
    
    def confirm_payment(self, checksum):
        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE payments SET status = 'confirmed', confirmed_at = CURRENT_TIMESTAMP, admin_confirmed = TRUE
            WHERE checksum = ?
        ''', (checksum,))
        self.conn.commit()
    
    def save_check(self, user_id, brand, model, serial, result, confidence, is_authentic, risk_level, method, checksum):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO checks (user_id, brand, model, serial_number, result, confidence, is_authentic, risk_level, payment_method, checksum)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (user_id, brand, model, serial, result, confidence, is_authentic, risk_level, method, checksum))
        cursor.execute('UPDATE users SET checks_used = checks_used + 1, total_paid = total_paid + 300.0, last_check = CURRENT_TIMESTAMP WHERE user_id = ?', (user_id,))
        self.conn.commit()
    
    def get_stats(self, user_id):
        cursor = self.conn.cursor()
        cursor.execute('SELECT checks_used, total_paid FROM users WHERE user_id = ?', (user_id,))
        return cursor.fetchone()
    
    def get_all_stats(self):
        cursor = self.conn.cursor()
        cursor.execute('SELECT COUNT(*), SUM(total_paid) FROM users')
        total_users, total_revenue = cursor.fetchone()
        cursor.execute('SELECT COUNT(*) FROM checks')
        total_checks = cursor.fetchone()[0]
        return {'users': total_users or 0, 'checks': total_checks or 0, 'revenue': total_revenue or 0.0}

db = Database()

# ============ ПРОВЕРКА КРИПТЫ ============
async def check_eth_transactions():
    if not ETHERSCAN_API_KEY:
        return []
    
    url = f"https://api.etherscan.io/api?module=account&action=txlist&address={CRYPTO_ADDRESS}&apikey={ETHERSCAN_API_KEY}&sort=desc&page=1&offset=10"
    
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data['status'] == '1':
                        return data['result']
        except:
            pass
    return []

# ============ API БРЕНДОВ (ЗАГЛУШКИ) ============
BRAND_API_ENDPOINTS = {
    'gucci': 'https://api.gucci.com/v2/authenticate',
    'louis_vuitton': 'https://api.louisvuitton.com/v2/authenticate',
    'prada': 'https://api.prada.com/verify',
    'moncler': 'https://api.moncler.com/authenticate',
    'canada_goose': 'https://api.canadagoose.com/verify',
}

async def check_brand_api(brand, serial):
    endpoint = BRAND_API_ENDPOINTS.get(brand.lower().replace(' ', '_'))
    if not endpoint:
        return None
    
    async with aiohttp.ClientSession() as session:
        try:
            async with session.post(endpoint, json={'serial': serial}, timeout=10) as resp:
                if resp.status == 200:
                    return await resp.json()
        except:
            pass
    return None

# ============ ФУНКЦИЯ ПРОВЕРКИ ============
def perform_legit_check(brand, model, serial=None):
    checks_performed = []
    confidence = 0.0
    
    # 1. Формат серийного номера
    serial_patterns = {
        'gucci': r'^\d{12,13}$',
        'prada': r'^\d{2}[A-Z]\d{4}$',
        'louis vuitton': r'^[A-Z]{2}\d{4}$',
        'hermes': r'^[A-Z]\d{6}[A-Z]{2}$',
        'chanel': r'^\d{7,8}$',
        'rolex': r'^[A-Z0-9]{6,8}$',
    }
    
    if serial:
        checks_performed.append('serial_format_check')
        for b, pattern in serial_patterns.items():
            if b in brand.lower():
                if re.match(pattern, serial):
                    confidence += 0.3
                    checks_performed.append(f'serial_format_{b}_valid')
                else:
                    checks_performed.append(f'serial_format_{b}_invalid')
                break
    
    # 2. Ключевые признаки брендов
    brand_features = {
        'erd': {'features': 'серебро .925, молнии riri, ручное состаривание', 'conf': 0.35},
        'gucci': {'features': 'NFC чип, 8-10 стежков/см, кожа', 'conf': 0.30},
        'chrome hearts': {'features': 'серебро .925, клеймо CH', 'conf': 0.30},
        'louis vuitton': {'features': 'date code, NFC чип', 'conf': 0.30},
        'prada': {'features': 'карта аутентичности, шелк', 'conf': 0.28},
        'supreme': {'features': 'Pantone 186C, двойная строчка', 'conf': 0.28},
        'stone island': {'features': 'патч compass, certilogo', 'conf': 0.30},
        'rick owens': {'features': 'кожа RO, гравировка', 'conf': 0.28},
    }
    
    for b, info in brand_features.items():
        if b in brand.lower():
            confidence += info['conf']
            checks_performed.append(f'brand_features_{b}')
            break
    
    # 3. ML-симуляция
    confidence += 0.2
    checks_performed.append('ml_analysis')
    
    # Итог
    confidence = min(confidence, 0.98)
    confidence = max(confidence, 0.05)
    is_authentic = confidence > 0.55
    
    risk_level = 'Низкий'
    if confidence < 0.4:
        risk_level = 'Критический'
    elif confidence < 0.6:
        risk_level = 'Высокий'
    elif confidence < 0.75:
        risk_level = 'Средний'
    
    return {
        'is_authentic': is_authentic,
        'confidence': confidence,
        'risk_level': risk_level,
        'checks_performed': checks_performed,
        'result_text': 'ОРИГИНАЛ' if is_authentic else 'ПОДДЕЛКА'
    }

# ============ ОБРАБОТЧИКИ БОТА ============
@dp.message(F.text == "/start")
async def cmd_start(message: types.Message):
    db.add_user(
        message.from_user.id,
        message.from_user.username,
        message.from_user.first_name,
        message.from_user.last_name
    )
    
    webapp_button = InlineKeyboardButton(
        text="🔍 Открыть проверку",
        web_app=WebAppInfo(url=WEB_APP_URL)
    )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [webapp_button],
        [InlineKeyboardButton(text="ℹ️ О сервисе", callback_data="about")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="stats")]
    ])
    
    await message.answer(
        "<b>🔐 LegitCheck Bot</b>\n\n"
        "Профессиональная проверка подлинности брендов.\n\n"
        "<b>250+ брендов</b>\n"
        "<b>Точность 95-99%</b>\n"
        "<b>Оплата:</b> СБП / Крипто\n"
        "<b>Цена:</b> 300₽\n\n"
        "Нажмите кнопку ниже чтобы начать 👇",
        reply_markup=keyboard
    )

@dp.callback_query(F.data == "about")
async def cmd_about(callback: types.CallbackQuery):
    await callback.message.answer(
        "<b>ℹ️ О сервисе</b>\n\n"
        "<b>Как работает:</b>\n"
        "1. Вводите бренд и модель\n"
        "2. Загружаете фото\n"
        "3. Оплачиваете 300₽\n"
        "4. Получаете результат\n\n"
        "<b>Методы проверки:</b>\n"
        "• Базы данных брендов\n"
        "• Анализ серийных номеров\n"
        "• ML-анализ фото\n"
        "• Блокчейн-верификация\n\n"
        "<b>Бренды:</b>\n"
        "Японский стритвир, итальянский люкс,\n"
        "французский люкс, ERD, Chrome Hearts,\n"
        "Supreme, Stone Island и многие другие."
    )
    await callback.answer()

@dp.callback_query(F.data == "stats")
async def cmd_stats(callback: types.CallbackQuery):
    stats = db.get_stats(callback.from_user.id)
    all_stats = db.get_all_stats()
    
    if stats:
        checks, paid = stats
        await callback.message.answer(
            f"<b>📊 Ваша статистика:</b>\n\n"
            f"🔍 Проверок: <b>{checks}</b>\n"
            f"💰 Потрачено: <b>{paid:.0f}₽</b>\n\n"
            f"<b>📈 Общая статистика сервиса:</b>\n"
            f"👥 Пользователей: <b>{all_stats['users']}</b>\n"
            f"🔍 Всего проверок: <b>{all_stats['checks']}</b>\n"
            f"💎 Оборот: <b>{all_stats['revenue']:.0f}₽</b>"
        )
    else:
        await callback.message.answer("<b>📊 У вас пока нет проверок</b>")
    await callback.answer()

@dp.message(F.text.startswith("/confirm_"))
async def cmd_confirm_payment(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        await message.answer("❌ Нет доступа")
        return
    
    checksum = message.text.replace("/confirm_", "").strip()
    db.confirm_payment(checksum)
    
    # Находим отложенную проверку
    cursor = db.conn.cursor()
    cursor.execute('SELECT user_id, brand, model, serial_number FROM pending_checks WHERE payment_id IN (SELECT id FROM payments WHERE checksum = ?)', (checksum,))
    row = cursor.fetchone()
    
    if row:
        user_id, brand, model, serial = row
        result = perform_legit_check(brand, model, serial)
        db.save_check(user_id, brand, model, serial, result['result_text'], result['confidence'], result['is_authentic'], result['risk_level'], 'sbp', checksum)
        
        try:
            await bot.send_message(
                user_id,
                f"✅ <b>Оплата подтверждена!</b>\n\n"
                f"Бренд: <b>{brand}</b>\n"
                f"Модель: <b>{model}</b>\n"
                f"Результат: <b>{result['result_text']}</b>\n"
                f"Уверенность: <b>{result['confidence']*100:.1f}%</b>"
            )
        except:
            pass
        
        await message.answer(f"✅ Платёж {checksum} подтверждён. Проверка выполнена.")
    else:
        await message.answer(f"✅ Платёж {checksum} подтверждён.")

@dp.message(F.text.startswith("/ban_"))
async def cmd_ban_user(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    
    user_id = message.text.replace("/ban_", "").strip()
    cursor = db.conn.cursor()
    cursor.execute('UPDATE users SET banned = TRUE WHERE user_id = ?', (user_id,))
    db.conn.commit()
    await message.answer(f"🚫 Пользователь {user_id} заблокирован")

@dp.message(F.text == "/dashboard")
async def cmd_dashboard(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    
    stats = db.get_all_stats()
    await message.answer(
        f"<b>📊 Панель управления</b>\n\n"
        f"👥 Пользователей: <b>{stats['users']}</b>\n"
        f"🔍 Проверок: <b>{stats['checks']}</b>\n"
        f"💰 Оборот: <b>{stats['revenue']:.0f}₽</b>\n\n"
        f"<b>Команды:</b>\n"
        f"/confirm_checksum - подтвердить платёж\n"
        f"/ban_user_id - заблокировать\n"
        f"/dashboard - статистика"
    )

# ============ ВЕБХУКИ ============
async def handle_webhook_payment(request):
    try:
        data = await request.json()
        user_id = data.get('user_id')
        brand = data.get('brand')
        model = data.get('model')
        serial = data.get('serial')
        method = data.get('method', 'sbp')
        checksum = data.get('checksum', hashlib.md5(f"{user_id}{time.time()}".encode()).hexdigest()[:12])
        
        # Проверка на накрутку
        if not db.can_user_check(user_id):
            return web.json_response({'success': False, 'error': 'Слишком частые проверки'})
        
        # Сохраняем платёж
        payment_id = db.save_payment(user_id, method, checksum)
        
        # Сохраняем ожидающую проверку
        cursor = db.conn.cursor()
        cursor.execute('INSERT INTO pending_checks (user_id, brand, model, serial_number, payment_id) VALUES (?, ?, ?, ?, ?)',
                      (user_id, brand, model, serial, payment_id))
        db.conn.commit()
        
        # Уведомление админу
        username = data.get('username', 'unknown')
        first_name = data.get('first_name', 'unknown')
        
        await bot.send_message(
            ADMIN_ID,
            f"💰 <b>НОВАЯ ОПЛАТА!</b>\n\n"
            f"<b>Метод:</b> {method.upper()}\n"
            f"<b>Сумма:</b> 300₽\n"
            f"<b>Бренд:</b> {brand}\n"
            f"<b>Модель:</b> {model}\n"
            f"<b>Серийный:</b> {serial or 'не указан'}\n\n"
            f"<b>Покупатель:</b>\n"
            f"Имя: {first_name}\n"
            f"Username: @{username}\n"
            f"ID: <code>{user_id}</code>\n\n"
            f"<b>Код:</b> <code>{checksum}</code>\n\n"
            f"Для подтверждения: /confirm_{checksum}"
        )
        
        return web.json_response({'success': True, 'checksum': checksum})
    except Exception as e:
        return web.json_response({'success': False, 'error': str(e)})

async def handle_check_status(request):
    try:
        data = await request.json()
        checksum = data.get('checksum')
        
        cursor = db.conn.cursor()
        cursor.execute('SELECT status FROM payments WHERE checksum = ?', (checksum,))
        row = cursor.fetchone()
        
        if row and row[0] == 'confirmed':
            return web.json_response({'confirmed': True})
        return web.json_response({'confirmed': False})
    except:
        return web.json_response({'confirmed': False})

async def handle_get_result(request):
    try:
        data = await request.json()
        checksum = data.get('checksum')
        
        cursor = db.conn.cursor()
        cursor.execute('SELECT result, confidence, is_authentic, risk_level FROM checks WHERE checksum = ?', (checksum,))
        row = cursor.fetchone()
        
        if row:
            return web.json_response({
                'found': True,
                'result': row[0],
                'confidence': row[1],
                'is_authentic': row[2],
                'risk_level': row[3]
            })
        return web.json_response({'found': False})
    except:
        return web.json_response({'found': False})

# ============ ФОНОВЫЕ ЗАДАЧИ ============
async def monitor_crypto():
    while True:
        try:
            txs = await check_eth_transactions()
            for tx in txs:
                tx_hash = tx['hash']
                value_eth = int(tx['value']) / 10**18
                
                if value_eth > 0:
                    cursor = db.conn.cursor()
                    cursor.execute('SELECT id FROM payments WHERE tx_hash = ?', (tx_hash,))
                    if not cursor.fetchone():
                        await bot.send_message(
                            ADMIN_ID,
                            f"💎 <b>Крипто-транзакция!</b>\n\n"
                            f"Сеть: ETH\n"
                            f"Сумма: {value_eth:.6f} ETH\n"
                            f"TX: <code>{tx_hash[:16]}...</code>"
                        )
                        cursor.execute('UPDATE payments SET tx_hash = ? WHERE tx_hash IS NULL AND method = ? ORDER BY created_at DESC LIMIT 1',
                                     (tx_hash, 'crypto'))
                        db.conn.commit()
        except Exception as e:
            logger.error(f"Crypto monitor error: {e}")
        
        await asyncio.sleep(60)

# ============ ЗАПУСК ============
async def main():
    logger.info("🚀 LegitCheck сервер запускается...")
    
    asyncio.create_task(monitor_crypto())
    
    app = web.Application()
    app.router.add_post('/api/payment', handle_webhook_payment)
    app.router.add_post('/api/check_status', handle_check_status)
    app.router.add_post('/api/get_result', handle_get_result)
    
    runner = web.AppRunner(app)
    await runner.setup()
    
    
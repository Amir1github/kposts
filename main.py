from flask_minify import Minify
from flask import Flask, render_template, request, jsonify, redirect, url_for, send_from_directory, make_response, Response
from flask_socketio import SocketIO, emit, join_room, leave_room
from werkzeug.middleware.proxy_fix import ProxyFix
import json
import os
from datetime import datetime, timedelta
import random
import string
import platform
from user_agents import parse as parse_user_agent

from werkzeug.utils import secure_filename
import sqlite3
import hashlib
import secrets
import re
from functools import lru_cache
from threading import Lock

app = Flask(__name__)
Minify(app=app, html=True, js=True, cssless=True)

# Блокировка для потокобезопасности
db_lock = Lock()

def get_db_connection():
    """Получение оптимизированного соединения с базой данных"""
    conn = sqlite3.connect('kposts.db', check_same_thread=False)
    # Настройки для максимальной производительности
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=NORMAL')
    conn.execute('PRAGMA cache_size=10000')
    conn.execute('PRAGMA temp_store=MEMORY')
    conn.execute('PRAGMA mmap_size=268435456')
    conn.execute('PRAGMA busy_timeout=30000')  # 30 секунд таймаут для блокировок
    # Не используем row_factory для обратной совместимости с существующим кодом
    return conn

# Инициализация SocketIO
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

# Настройки для загрузки файлов
UPLOAD_FOLDER_IMAGES = 'static/images'
UPLOAD_FOLDER_VIDEOS = 'static/videos'
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
ALLOWED_VIDEO_EXTENSIONS = {'mp4', 'webm', 'mov', 'avi'}
ALLOWED_EXTENSIONS = ALLOWED_IMAGE_EXTENSIONS.union(ALLOWED_VIDEO_EXTENSIONS)

# Ограничения размера файлов
MAX_IMAGE_SIZE = 50 * 1024 * 1024  # 50MB для изображений
MAX_VIDEO_SIZE = 200 * 1024 * 1024  # 200MB для видео
MAX_CONTENT_LENGTH = 250 * 1024 * 1024  # Общий максимум 250MB

app.config['UPLOAD_FOLDER_IMAGES'] = UPLOAD_FOLDER_IMAGES
app.config['UPLOAD_FOLDER_VIDEOS'] = UPLOAD_FOLDER_VIDEOS
app.config['MAX_CONTENT_LENGTH'] = MAX_CONTENT_LENGTH
app.config['SECRET_KEY'] = secrets.token_hex(32)  # Для сессий

# Инициализация базы данных
def init_database():
    conn = sqlite3.connect('kposts.db')
    # КРИТИЧЕСКИ ВАЖНО: PRAGMA настройки должны быть установлены ДО любых других операций
    # и ДО начала транзакции
    try:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=NORMAL')
        conn.execute('PRAGMA cache_size=10000')
        conn.execute('PRAGMA temp_store=MEMORY')
        conn.execute('PRAGMA mmap_size=268435456')
        conn.execute('PRAGMA busy_timeout=30000')
    except Exception as e:
        print(f"Warning: Could not apply all PRAGMA settings: {e}")
    
    cursor = conn.cursor()
    print("KirixHost Application ready")
    
    # Создание таблицы пользователей
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            first_name TEXT NOT NULL,
            last_name TEXT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            avatar_type TEXT DEFAULT 'color',
            avatar_value TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_active BOOLEAN DEFAULT 1,
            last_post_time TIMESTAMP
        )
    ''')
    
    # Обновляем таблицу пользователей, добавляем новые колонки если их нет
    cursor.execute("PRAGMA table_info(users)")
    columns = [column[1] for column in cursor.fetchall()]
    
    if 'last_post_time' not in columns:
        cursor.execute('ALTER TABLE users ADD COLUMN last_post_time TIMESTAMP')
    
    if 'avatar_type' not in columns:
        cursor.execute('ALTER TABLE users ADD COLUMN avatar_type TEXT DEFAULT "color"')
    
    if 'avatar_value' not in columns:
        # Добавляем колонку и устанавливаем случайные цвета для существующих пользователей
        cursor.execute('ALTER TABLE users ADD COLUMN avatar_value TEXT')
        cursor.execute('SELECT id FROM users WHERE avatar_value IS NULL')
        users_without_avatar = cursor.fetchall()
        
        for user in users_without_avatar:
            random_color = generate_random_color()
            cursor.execute('UPDATE users SET avatar_value = ? WHERE id = ?', (random_color, user[0]))
    
    if 'is_admin' not in columns:
        cursor.execute('ALTER TABLE users ADD COLUMN is_admin BOOLEAN DEFAULT 0')
        # Автоматически делаем главного админа
        cursor.execute('UPDATE users SET is_admin = 1 WHERE email = ?', ('vermaxtj55@gmail.com',))
        print("Added is_admin column and set main admin")
    
    if 'is_verified' not in columns:
        cursor.execute('ALTER TABLE users ADD COLUMN is_verified BOOLEAN DEFAULT 0')
        print("Added is_verified column for verification system")
    
    if 'bio' not in columns:
        cursor.execute('ALTER TABLE users ADD COLUMN bio TEXT')
        print("Added bio column for user description")
    
    # Миграция: сбрасываем все last_post_time для перехода на UTC
    # Это нужно сделать только один раз после перехода на UTC
    cursor.execute('UPDATE users SET last_post_time = NULL WHERE last_post_time IS NOT NULL')
    print("Migrated: Reset all last_post_time values for UTC transition")
    
    # Создание таблицы сессий
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            session_token TEXT UNIQUE NOT NULL,
            browser TEXT,
            browser_version TEXT,
            os TEXT,
            device_type TEXT,
            ip_address TEXT,
            is_current BOOLEAN DEFAULT 0,
            last_activity TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    # Миграция: добавляем новые колонки если их нет
    cursor.execute("PRAGMA table_info(sessions)")
    session_columns = [column[1] for column in cursor.fetchall()]
    
    if 'browser' not in session_columns:
        cursor.execute('ALTER TABLE sessions ADD COLUMN browser TEXT')
    if 'browser_version' not in session_columns:
        cursor.execute('ALTER TABLE sessions ADD COLUMN browser_version TEXT')
    if 'os' not in session_columns:
        cursor.execute('ALTER TABLE sessions ADD COLUMN os TEXT')
    if 'device_type' not in session_columns:
        cursor.execute('ALTER TABLE sessions ADD COLUMN device_type TEXT')
    if 'ip_address' not in session_columns:
        cursor.execute('ALTER TABLE sessions ADD COLUMN ip_address TEXT')
    if 'is_current' not in session_columns:
        cursor.execute('ALTER TABLE sessions ADD COLUMN is_current BOOLEAN DEFAULT 0')
    if 'last_activity' not in session_columns:
        cursor.execute('ALTER TABLE sessions ADD COLUMN last_activity TIMESTAMP')
        # Устанавливаем текущее время для существующих записей
        cursor.execute('UPDATE sessions SET last_activity = created_at WHERE last_activity IS NULL')
    
    # Создание таблицы постов
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS posts (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            author_name TEXT NOT NULL,
            text TEXT NOT NULL,
            images TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_sensitive BOOLEAN DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    # Проверяем и добавляем колонку is_sensitive если её нет
    cursor.execute("PRAGMA table_info(posts)")
    post_columns = [column[1] for column in cursor.fetchall()]
    
    if 'is_sensitive' not in post_columns:
        cursor.execute('ALTER TABLE posts ADD COLUMN is_sensitive BOOLEAN DEFAULT 0')
        print("Added is_sensitive column to posts table")
    
    # Создание таблицы для лайков/дизлайков
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS post_reactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            reaction_type TEXT NOT NULL CHECK (reaction_type IN ('like', 'dislike')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (post_id) REFERENCES posts (id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
            UNIQUE(post_id, user_id)
        )
    ''')
    
    # Создание таблицы комментариев
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            author_name TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (post_id) REFERENCES posts (id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        )
    ''')
    
    # Создание таблицы реакций на комментарии
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS comment_reactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comment_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            reaction_type TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (comment_id) REFERENCES comments (id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
            UNIQUE(comment_id, user_id)
        )
    ''')
    
    # Создание индексов для быстрого поиска
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_post_reactions_post_id 
        ON post_reactions (post_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_post_reactions_user_id 
        ON post_reactions (user_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_comments_post_id 
        ON comments (post_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_comments_user_id 
        ON comments (user_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_comment_reactions_comment_id 
        ON comment_reactions (comment_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_comment_reactions_user_id 
        ON comment_reactions (user_id)
    ''')
    
    # Создание таблицы уведомлений
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            type TEXT NOT NULL,
            content TEXT NOT NULL,
            is_read BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            link TEXT,
            sender_id INTEGER,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
            FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE SET NULL
        )
    ''')
    
    # Создание индекса для быстрого поиска уведомлений по пользователю
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_notifications_user_id 
        ON notifications (user_id)
    ''')
    
    # Создание индекса для сортировки уведомлений по времени
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_notifications_created_at 
        ON notifications (created_at)
    ''')
    
    # Создание таблицы подписок
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS followers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            follower_id INTEGER NOT NULL,
            following_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (follower_id) REFERENCES users (id) ON DELETE CASCADE,
            FOREIGN KEY (following_id) REFERENCES users (id) ON DELETE CASCADE,
            UNIQUE(follower_id, following_id)
        )
    ''')
    
    # Создание индексов для быстрого поиска подписок
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_followers_follower_id 
        ON followers (follower_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_followers_following_id 
        ON followers (following_id)
    ''')
    
    # Создание таблицы чатов (диалогов)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS chats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user1_id INTEGER NOT NULL,
            user2_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_message_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user1_id) REFERENCES users (id) ON DELETE CASCADE,
            FOREIGN KEY (user2_id) REFERENCES users (id) ON DELETE CASCADE
        )
    ''')
    
    # Создание таблицы сообщений
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            media_url TEXT,
            media_type TEXT,
            is_read BOOLEAN DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (chat_id) REFERENCES chats (id) ON DELETE CASCADE,
            FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE CASCADE
        )
    ''')
    
    # Проверяем, есть ли колонки для медиа в таблице messages
    cursor.execute("PRAGMA table_info(messages)")
    columns = [column[1] for column in cursor.fetchall()]
    
    if 'media_url' not in columns:
        cursor.execute('ALTER TABLE messages ADD COLUMN media_url TEXT')
        print("Added media_url column to messages table")
    
    if 'media_type' not in columns:
        cursor.execute('ALTER TABLE messages ADD COLUMN media_type TEXT')
        print("Added media_type column to messages table")
    
    # Создание индексов для быстрого поиска сообщений
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_messages_chat_id 
        ON messages (chat_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_messages_sender_id 
        ON messages (sender_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_messages_created_at 
        ON messages (created_at)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_chats_user1_id 
        ON chats (user1_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_chats_user2_id 
        ON chats (user2_id)
    ''')
    
    # Создание таблицы для отслеживания удаленных сообщений
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS deleted_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            deleted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(message_id, user_id),
            FOREIGN KEY (message_id) REFERENCES messages (id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        )
    ''')
    
    # Создание индекса для быстрого поиска удаленных сообщений
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_deleted_messages_user_id 
        ON deleted_messages (user_id)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_deleted_messages_message_id 
        ON deleted_messages (message_id)
    ''')
    
    # КРИТИЧЕСКИ ВАЖНЫЕ индексы для оптимизации запросов постов
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_posts_created_at 
        ON posts (created_at DESC)
    ''')
    
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_posts_user_id 
        ON posts (user_id)
    ''')
    
    # Составной индекс для популярных постов (реакции + время)
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_post_reactions_post_id_type 
        ON post_reactions (post_id, reaction_type)
    ''')
    
    # Индекс для пользовательских реакций (для быстрого поиска реакции пользователя)
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_post_reactions_user_post 
        ON post_reactions (user_id, post_id)
    ''')
    
    # PRAGMA настройки уже установлены в начале функции
    # Теперь просто коммитим и закрываем соединение
    conn.commit()
    conn.close()
    print("Database initialization completed with performance optimizations")

@app.route('/.well-known/discord', methods=['GET'])
def discord_verification():
    content = "dh=e374a2c68e55996fd0c62cfdc35e8d2ccec9d327"
    return Response(content, mimetype='text/plain')
    
def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def is_image_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS

def is_video_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_VIDEO_EXTENSIONS

def get_file_type(filename):
    """Возвращает тип файла: 'image' или 'video'"""
    if is_image_file(filename):
        return 'image'
    elif is_video_file(filename):
        return 'video'
    return None

def get_utc_time():
    """Получение текущего времени в локальном часовом поясе"""
    local_time = datetime.now()
    return local_time.strftime("%Y-%m-%d %H:%M:%S")

def format_time_for_display(utc_time_str):
    """
    Конвертирует локальное время в читаемый формат для отображения
    
    Args:
        utc_time_str (str): Время в формате "YYYY-MM-DD HH:MM:SS" (локальное)
    
    Returns:
        dict: Словарь с различными форматами времени
    """
    try:
        # Парсим локальное время
        local_time = datetime.strptime(utc_time_str, "%Y-%m-%d %H:%M:%S")
        now = datetime.now()
        
        # Вычисляем разницу
        time_diff = now - local_time
        
        # Форматируем для отображения
        if time_diff.total_seconds() < 3:
            # Меньше 3 секунд - показываем "только что"
            display_time = "только что"
            relative_time = "только что"
        elif time_diff.total_seconds() < 60:
            # Меньше минуты
            seconds = int(time_diff.total_seconds())
            display_time = f"{seconds} сек. назад"
            relative_time = f"{seconds} сек. назад"
        elif time_diff.total_seconds() < 3600:
            # Меньше часа
            minutes = int(time_diff.total_seconds() // 60)
            display_time = f"{minutes} мин. назад"
            relative_time = f"{minutes} мин. назад"
        elif time_diff.total_seconds() < 86400:
            # Меньше дня
            hours = int(time_diff.total_seconds() // 3600)
            display_time = f"{hours} ч. назад"
            relative_time = f"{hours} ч. назад"
        elif time_diff.total_seconds() < 604800:
            # Меньше недели
            days = int(time_diff.total_seconds() // 86400)
            display_time = f"{days} дн. назад"
            relative_time = f"{days} дн. назад"
        else:
            # Больше недели - показываем дату
            display_time = local_time.strftime("%d.%m.%Y %H:%M")
            relative_time = local_time.strftime("%d.%m.%Y")
        
        return {
            'utc': utc_time_str,
            'display': display_time,
            'relative': relative_time,
            'full': local_time.strftime("%d.%m.%Y в %H:%M"),
            'iso': local_time.isoformat(),
            'timestamp': int(local_time.timestamp())
        }
    except Exception as e:
        print(f"Ошибка форматирования времени: {e}")
        return {
            'utc': utc_time_str,
            'display': "недавно",
            'relative': "недавно",
            'full': utc_time_str,
            'iso': utc_time_str,
            'timestamp': 0
        }

def hash_password(password):
    """Хеширование пароля с солью"""
    salt = secrets.token_hex(16)
    password_hash = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), 100000)
    return salt + password_hash.hex()

def verify_password(password, hashed_password):
    """Проверка пароля"""
    salt = hashed_password[:32]
    stored_hash = hashed_password[32:]
    password_hash = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), 100000)
    return password_hash.hex() == stored_hash

def validate_email(email):
    """Простая валидация email"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(pattern, email) is not None

def validate_username(username):
    """Валидация username (только буквы, цифры, подчеркивания, 3-30 символов)"""
    pattern = r'^[a-zA-Z0-9_]{3,30}$'
    return re.match(pattern, username) is not None

def generate_session_token():
    """Генерация токена сессии"""
    return secrets.token_urlsafe(32)

def get_browser_info(user_agent_string):
    """Получение информации о браузере из User-Agent"""
    try:
        user_agent = parse_user_agent(user_agent_string)
        
        browser = user_agent.browser.family or "Неизвестный браузер"
        browser_version = user_agent.browser.version_string or ""
        os = user_agent.os.family or "Неизвестная ОС"
        device_type = "Мобильный" if user_agent.is_mobile else "Десктоп"
        
        # Короткие названия для популярных браузеров
        if "Chrome" in browser:
            browser = "Chrome"
        elif "Firefox" in browser:
            browser = "Firefox"
        elif "Safari" in browser:
            browser = "Safari"
        elif "Edge" in browser:
            browser = "Edge"
        elif "Opera" in browser:
            browser = "Opera"
        
        # Короткие названия для ОС
        if "Windows" in os:
            os = "Windows"
        elif "Mac" in os:
            os = "macOS"
        elif "Linux" in os:
            os = "Linux"
        elif "Android" in os:
            os = "Android"
        elif "iOS" in os:
            os = "iOS"
        
        return {
            'browser': browser,
            'browser_version': browser_version,
            'os': os,
            'device_type': device_type
        }
    except Exception as e:
        print(f"Ошибка парсинга User-Agent: {e}")
        return {
            'browser': "Неизвестный браузер",
            'browser_version': "",
            'os': "Неизвестная ОС",
            'device_type': "Неизвестное устройство"
        }



def create_session(user_id):
    """Создание сессии для пользователя"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    session_token = generate_session_token()
    # Сессия действует 30 дней
    expires_at = datetime.now() + timedelta(days=30)
    
    # Получаем информацию о браузере и IP
    user_agent_string = request.headers.get('User-Agent', '')
    browser_info = get_browser_info(user_agent_string)
    
    # Получаем IP адрес пользователя
    ip_address = request.environ.get('HTTP_X_FORWARDED_FOR', request.environ.get('REMOTE_ADDR', '127.0.0.1'))
    if ',' in ip_address:
        ip_address = ip_address.split(',')[0].strip()
    
    # Убираем флаг is_current со всех предыдущих сессий этого пользователя
    cursor.execute('UPDATE sessions SET is_current = 0 WHERE user_id = ?', (user_id,))
    
    # Создаем новую сессию (без геолокации)
    cursor.execute('''
        INSERT INTO sessions (
            user_id, session_token, browser, browser_version, os, device_type, 
            ip_address, is_current, last_activity, expires_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, datetime('now'), ?)
    ''', (
        user_id, session_token, browser_info['browser'], browser_info['browser_version'],
        browser_info['os'], browser_info['device_type'], ip_address, expires_at
    ))
    
    conn.commit()
    conn.close()
    return session_token

def get_user_by_session(session_token):
    """Получение пользователя по токену сессии"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT u.id, u.first_name, u.last_name, u.username, u.email, u.last_post_time, u.avatar_type, u.avatar_value, u.is_admin, u.is_verified, u.bio
        FROM users u
        JOIN sessions s ON u.id = s.user_id
        WHERE s.session_token = ? AND s.expires_at > datetime('now')
    ''', (session_token,))
    
    user = cursor.fetchone()
    
    if user:
        # Убираем флаг is_current со всех сессий этого пользователя
        cursor.execute('UPDATE sessions SET is_current = 0 WHERE user_id = ?', (user[0],))
        
        # Устанавливаем is_current = 1 для текущей сессии и обновляем время активности
        cursor.execute('''
            UPDATE sessions 
            SET last_activity = datetime('now'), is_current = 1
            WHERE session_token = ?
        ''', (session_token,))
        conn.commit()
        
        conn.close()
        return {
            'id': user[0],
            'first_name': user[1],
            'last_name': user[2],
            'username': user[3],
            'email': user[4],
            'last_post_time': user[5],
            'avatar_type': user[6],
            'avatar_value': user[7],
            'is_admin': bool(user[8]),
            'is_verified': bool(user[9]),
            'bio': user[10] if user[10] else ''
        }
    
    conn.close()
    return None

def delete_session(session_token):
    """Удаление сессии (выход из аккаунта)"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('DELETE FROM sessions WHERE session_token = ?', (session_token,))
    conn.commit()
    conn.close()

def can_user_post(user_id):
    """Проверка, может ли пользователь создать пост (не чаще раза в 15 секунд)"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT last_post_time FROM users WHERE id = ?', (user_id,))
    result = cursor.fetchone()
    
    if not result or not result[0]:
        conn.close()
        return True
    
    try:
        last_post_time = datetime.strptime(result[0], '%Y-%m-%d %H:%M:%S')
        time_diff = datetime.utcnow() - last_post_time
        
        # Проверка на разумную разницу во времени
        if time_diff.total_seconds() > 86400:  # 24 часа
            print(f"Large time difference detected for user {user_id}, resetting last_post_time")
            cursor.execute('UPDATE users SET last_post_time = NULL WHERE id = ?', (user_id,))
            conn.commit()
            conn.close()
            return True
        
        conn.close()
        return time_diff.total_seconds() >= 15
    except ValueError as e:
        print(f"Error parsing last_post_time for user {user_id}: {str(e)}, resetting")
        cursor.execute('UPDATE users SET last_post_time = NULL WHERE id = ?', (user_id,))
        conn.commit()
        conn.close()
        return True

def update_user_last_post_time(user_id):
    """Обновление времени последнего поста пользователя"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    current_time = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    cursor.execute('UPDATE users SET last_post_time = ? WHERE id = ?', (current_time, user_id))
    
    conn.commit()
    conn.close()

def generate_random_color():
    """Генерация случайного цвета для аватарки"""
    colors = [
        '#FF6B6B', '#4ECDC4', '#45B7D1', '#96CEB4', '#FFEAA7',
        '#DDA0DD', '#98D8C8', '#F7DC6F', '#BB8FCE', '#85C1E9',
        '#F8C471', '#82E0AA', '#F1948A', '#85C1E9', '#D7DBDD',
        '#AED6F1', '#A9DFBF', '#F9E79F', '#D2B4DE', '#AED6F1'
    ]
    return random.choice(colors)

def allowed_avatar_file(filename):
    """Проверка допустимых форматов для аватарки"""
    avatar_extensions = {'png', 'jpg', 'jpeg', 'gif'}
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in avatar_extensions

def save_avatar(avatar_file, user_id):
    """Сохранение файла аватарки"""
    if avatar_file and allowed_avatar_file(avatar_file.filename):
        # Создаем папку для аватарок если её нет
        avatar_folder = 'static/avatars'
        if not os.path.exists(avatar_folder):
            os.makedirs(avatar_folder)
        
        # Генерируем безопасное имя файла
        filename = secure_filename(avatar_file.filename)
        file_extension = filename.rsplit('.', 1)[1].lower()
        filename = f"avatar_{user_id}_{secrets.token_hex(8)}.{file_extension}"
        
        filepath = os.path.join(avatar_folder, filename)
        
        try:
            avatar_file.save(filepath)
            return f'/static/avatars/{filename}'
        except Exception as e:
            print(f"Error saving avatar: {str(e)}")
            return None
    return None

def delete_old_avatar(avatar_path):
    """Удаление старого файла аватарки"""
    if avatar_path and avatar_path.startswith('/static/avatars/'):
        try:
            file_path = avatar_path[1:]  # Убираем первый слеш
            if os.path.exists(file_path):
                os.remove(file_path)
        except Exception as e:
            print(f"Error deleting old avatar: {str(e)}")
    
# Создание необходимых директорий при запуске
def ensure_directories():
    if not os.path.exists(UPLOAD_FOLDER_IMAGES):
        os.makedirs(UPLOAD_FOLDER_IMAGES)
    
    if not os.path.exists(UPLOAD_FOLDER_VIDEOS):
        os.makedirs(UPLOAD_FOLDER_VIDEOS)
    
    # Создаем папку для аватарок
    avatar_folder = 'static/avatars'
    if not os.path.exists(avatar_folder):
        os.makedirs(avatar_folder)

ensure_directories()
init_database()

@app.route('/favicon.ico')
def favicon():
    return send_from_directory(os.path.join(app.root_path, 'static'),
                               'favicon.ico', mimetype='image/vnd.microsoft.icon')

# ЭНДПОИНТЫ ДЛЯ АККАУНТОВ

@app.route('/api/check-username/<username>')
def check_username(username):
    """Проверка доступности username"""
    if not validate_username(username):
        return jsonify({
            'success': False,
            'available': False,
            'error': 'Username должен содержать только буквы, цифры и подчеркивания (3-30 символов)'
        })
    
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT id FROM users WHERE username = ?', (username,))
    user = cursor.fetchone()
    conn.close()
    
    return jsonify({
        'success': True,
        'available': user is None,
        'message': 'Username доступен' if user is None else 'Username уже занят'
    })

@app.route('/api/check-email/<email>')
def check_email(email):
    """Проверка доступности email"""
    if not validate_email(email):
        return jsonify({
            'success': False,
            'available': False,
            'error': 'Неверный формат email'
        })
    
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('SELECT id FROM users WHERE email = ?', (email,))
    user = cursor.fetchone()
    conn.close()
    
    return jsonify({
        'success': True,
        'available': user is None,
        'message': 'Email доступен' if user is None else 'Email уже используется'
    })

@app.route('/api/register', methods=['POST'])
def register():
    """Регистрация нового пользователя"""
    try:
        data = request.get_json()
        
        first_name = data.get('first_name', '').strip()
        last_name = data.get('last_name', '').strip()
        username = data.get('username', '').strip()
        email = data.get('email', '').strip()
        password = data.get('password', '')
        
        # Валидация данных (остается без изменений)
        if not first_name or not username or not email or not password:
            return jsonify({
                'success': False,
                'error': 'Имя, username, email и пароль обязательны'
            }), 400
        
        if not validate_username(username):
            return jsonify({
                'success': False,
                'error': 'Username должен содержать только буквы, цифры и подчеркивания (3-30 символов)'
            }), 400
        
        if not validate_email(email):
            return jsonify({
                'success': False,
                'error': 'Неверный формат email'
            }), 400
        
        if len(password) < 6:
            return jsonify({
                'success': False,
                'error': 'Пароль должен содержать минимум 6 символов'
            }), 400
        
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверка уникальности username и email
        cursor.execute('SELECT id FROM users WHERE username = ? OR email = ?', (username, email))
        existing_user = cursor.fetchone()
        
        if existing_user:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Username или email уже используется'
            }), 400
        
        # Создание пользователя с случайным цветом аватарки
        password_hash = hash_password(password)
        random_color = generate_random_color()
        is_admin = 1 if email == 'vermaxtj55@gmail.com' else 0
        
        cursor.execute('''
            INSERT INTO users (first_name, last_name, username, email, password_hash, avatar_type, avatar_value, is_admin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (first_name, last_name, username, email, password_hash, 'color', random_color, is_admin))
        
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        # Создание сессии
        session_token = create_session(user_id)
        
        response = make_response(jsonify({
            'success': True,
            'message': 'Регистрация успешна',
            'user': {
                'id': user_id,
                'first_name': first_name,
                'last_name': last_name,
                'username': username,
                'email': email,
                'avatar_type': 'color',
                'avatar_value': random_color,
                'is_admin': bool(is_admin)
            }
        }))
        
        # Установка cookie с токеном сессии
        response.set_cookie('session_token', session_token, max_age=30*24*60*60, httponly=True)
        
        return response
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/login', methods=['POST'])
def login():
    """Вход в аккаунт"""
    try:
        data = request.get_json()
        
        email = data.get('email', '').strip()
        password = data.get('password', '')
        
        if not email or not password:
            return jsonify({
                'success': False,
                'error': 'Email и пароль обязательны'
            }), 400
        
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT id, first_name, last_name, username, email, password_hash, avatar_type, avatar_value, is_admin
            FROM users WHERE email = ? AND is_active = 1
        ''', (email,))
        
        user = cursor.fetchone()
        conn.close()
        
        if not user or not verify_password(password, user[5]):
            return jsonify({
                'success': False,
                'error': 'Неверный email или пароль'
            }), 401
        
        # Создание сессии
        session_token = create_session(user[0])
        
        response = make_response(jsonify({
            'success': True,
            'message': 'Вход выполнен успешно',
            'user': {
                'id': user[0],
                'first_name': user[1],
                'last_name': user[2],
                'username': user[3],
                'email': user[4],
                'avatar_type': user[6],
                'avatar_value': user[7],
                'is_admin': bool(user[8])
            }
        }))
        
        # Установка cookie с токеном сессии
        response.set_cookie('session_token', session_token, max_age=30*24*60*60, httponly=True)
        
        return response
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/logout', methods=['POST'])
def logout():
    """Выход из аккаунта"""
    session_token = request.cookies.get('session_token')
    
    if session_token:
        delete_session(session_token)
    
    response = make_response(jsonify({
        'success': True,
        'message': 'Выход выполнен успешно'
    }))
    
    response.set_cookie('session_token', '', expires=0)
    return response

@app.route('/api/me')
def get_current_user():
    """Получение информации о текущем пользователе"""
    session_token = request.cookies.get('session_token')
    
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Не авторизован'
        }), 401
    
    user = get_user_by_session(session_token)
    
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    return jsonify({
        'success': True,
        'user': user
    })

@app.route('/api/profile/update', methods=['POST'])
def update_profile():
    """Обновление профиля пользователя"""
    session_token = request.cookies.get('session_token')
    
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Не авторизован'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        data = request.get_json()
        
        first_name = data.get('first_name', '').strip()
        last_name = data.get('last_name', '').strip()
        username = data.get('username', '').strip()
        
        # Валидация данных
        if not first_name or not username:
            return jsonify({
                'success': False,
                'error': 'Имя и username обязательны'
            }), 400
        
        if not validate_username(username):
            return jsonify({
                'success': False,
                'error': 'Username должен содержать только буквы, цифры и подчеркивания (3-30 символов)'
            }), 400
        
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверка уникальности username (если изменился)
        if username != user['username']:
            cursor.execute('SELECT id FROM users WHERE username = ?', (username,))
            existing_user = cursor.fetchone()
            
            if existing_user:
                conn.close()
                return jsonify({
                    'success': False,
                    'error': 'Username уже занят'
                }), 400
        
        # Получаем bio из данных
        bio = data.get('bio', '').strip()
        
        # Валидация bio (максимум 500 символов)
        if len(bio) > 500:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Описание не может быть длиннее 500 символов'
            }), 400
        
        # Обновление данных пользователя
        cursor.execute('''
            UPDATE users 
            SET first_name = ?, last_name = ?, username = ?, bio = ?
            WHERE id = ?
        ''', (first_name, last_name, username, bio, user['id']))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Профиль успешно обновлен',
            'user': {
                'id': user['id'],
                'first_name': first_name,
                'last_name': last_name,
                'username': username,
                'email': user['email'],
                'avatar_type': user['avatar_type'],
                'avatar_value': user['avatar_value'],
                'bio': bio
            }
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/profile/avatar', methods=['POST'])
def update_avatar():
    """Обновление аватарки пользователя"""
    session_token = request.cookies.get('session_token')
    
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Не авторизован'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        avatar_type = request.form.get('avatar_type', 'color')
        
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        if avatar_type == 'color':
            # Смена на цветную аватарку
            color = request.form.get('color', generate_random_color())
            
            # Удаляем старый файл аватарки если был
            if user['avatar_type'] == 'image':
                delete_old_avatar(user['avatar_value'])
            
            cursor.execute('''
                UPDATE users 
                SET avatar_type = ?, avatar_value = ?
                WHERE id = ?
            ''', ('color', color, user['id']))
            
            avatar_value = color
            
        elif avatar_type == 'image':
            # Загрузка файла аватарки
            avatar_file = request.files.get('avatar_file')
            
            if not avatar_file:
                return jsonify({
                    'success': False,
                    'error': 'Файл аватарки не загружен'
                }), 400
            
            avatar_path = save_avatar(avatar_file, user['id'])
            
            if not avatar_path:
                return jsonify({
                    'success': False,
                    'error': 'Ошибка сохранения аватарки'
                }), 500
            
            # Удаляем старый файл аватарки если был
            if user['avatar_type'] == 'image':
                delete_old_avatar(user['avatar_value'])
            
            cursor.execute('''
                UPDATE users 
                SET avatar_type = ?, avatar_value = ?
                WHERE id = ?
            ''', ('image', avatar_path, user['id']))
            
            avatar_value = avatar_path
            
        else:
            return jsonify({
                'success': False,
                'error': 'Неверный тип аватарки'
            }), 400
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Аватарка успешно обновлена',
            'avatar_type': avatar_type,
            'avatar_value': avatar_value
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/settings')
def settings_page():
    """Страница настроек профиля"""
    return render_template('settings.html')

@app.route('/profile/@<username>')
def profile_page(username):
    """Страница профиля пользователя"""
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем информацию о пользователе
        cursor.execute('''
            SELECT id, first_name, last_name, username, email, avatar_type, avatar_value, created_at, is_admin, is_verified, bio
            FROM users 
            WHERE username = ?
        ''', (username,))
        
        user_data = cursor.fetchone()
        
        if not user_data:
            conn.close()
            return render_template('error_404.html'), 404
        
        user = {
            'id': user_data[0],
            'first_name': user_data[1],
            'last_name': user_data[2],
            'username': user_data[3],
            'email': user_data[4],
            'avatar_type': user_data[5],
            'avatar_value': user_data[6],
            'created_at': user_data[7],
            'is_admin': bool(user_data[8]),
            'is_verified': bool(user_data[9]),
            'bio': user_data[10] if user_data[10] else ''
        }
        
        # Получаем статистику пользователя
        cursor.execute('SELECT COUNT(*) FROM posts WHERE user_id = ?', (user['id'],))
        posts_count = cursor.fetchone()[0]
        
        cursor.execute('SELECT COUNT(*) FROM followers WHERE following_id = ?', (user['id'],))
        followers_count = cursor.fetchone()[0]
        
        cursor.execute('SELECT COUNT(*) FROM followers WHERE follower_id = ?', (user['id'],))
        following_count = cursor.fetchone()[0]
        
        stats = {
            'posts_count': posts_count,
            'followers_count': followers_count,
            'following_count': following_count
        }
        
        # Посты теперь загружаются через API отдельно
        
        # Проверяем авторизацию текущего пользователя
        current_user_id = None
        is_own_profile = False
        is_following = False
        
        session_token = request.cookies.get('session_token')
        if session_token:
            current_user = get_user_by_session(session_token)
            if current_user:
                current_user_id = current_user['id']
                is_own_profile = current_user_id == user['id']
                
                # Проверяем, подписан ли текущий пользователь на этого пользователя
                if not is_own_profile:
                    cursor.execute('''
                        SELECT id FROM followers 
                        WHERE follower_id = ? AND following_id = ?
                    ''', (current_user_id, user['id']))
                    is_following = cursor.fetchone() is not None
        
        conn.close()
        
        return render_template('profile.html', 
                             user=user, 
                             stats=stats,
                             is_own_profile=is_own_profile,
                             is_following=is_following)
        
    except Exception as e:
        print(f"Error in profile_page: {str(e)}")
        return render_template('error_404.html'), 404

@app.route('/api/users/<int:user_id>/follow', methods=['POST'])
def follow_user(user_id):
    """Подписка/отписка от пользователя"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация'
        }), 401
    
    current_user = get_user_by_session(session_token)
    if not current_user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    # Нельзя подписываться на самого себя
    if current_user['id'] == user_id:
        return jsonify({
            'success': False,
            'error': 'Нельзя подписываться на самого себя'
        }), 400
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверяем, существует ли пользователь
        cursor.execute('SELECT id, username FROM users WHERE id = ?', (user_id,))
        target_user = cursor.fetchone()
        if not target_user:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пользователь не найден'
            }), 404
        
        # Проверяем, подписан ли уже
        cursor.execute('''
            SELECT id FROM followers 
            WHERE follower_id = ? AND following_id = ?
        ''', (current_user['id'], user_id))
        
        follow_record = cursor.fetchone()
        
        if follow_record:
            # Отписываемся
            cursor.execute('''
                DELETE FROM followers 
                WHERE follower_id = ? AND following_id = ?
            ''', (current_user['id'], user_id))
            is_following = False
            message = 'Вы отписались от пользователя'
        else:
            # Подписываемся
            cursor.execute('''
                INSERT INTO followers (follower_id, following_id, created_at)
                VALUES (?, ?, ?)
            ''', (current_user['id'], user_id, get_utc_time()))
            is_following = True
            message = 'Вы подписались на пользователя'
            
            # Создаем уведомление для пользователя о новом подписчике
            target_username = target_user[1]
            notification_content = json.dumps({
                'follower_username': current_user['username'],
                'text': f"@{current_user['username']} подписался на вас"
            })
            create_notification(
                user_id,  # кому уведомление
                'new_follower',  # тип уведомления
                notification_content,  # содержимое
                f"/profile/@{current_user['username']}",  # ссылка на профиль подписчика
                current_user['id'],  # ID отправителя
                conn
            )
        
        # Получаем обновленные счетчики подписчиков
        cursor.execute('SELECT COUNT(*) FROM followers WHERE following_id = ?', (user_id,))
        followers_count = cursor.fetchone()[0]
        
        cursor.execute('SELECT COUNT(*) FROM followers WHERE follower_id = ?', (user_id,))
        following_count = cursor.fetchone()[0]
        
        conn.commit()
        conn.close()
        
        # Отправляем обновление через WebSocket
        try:
            broadcast_followers_count_update(user_id, followers_count, following_count)
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления о подписчиках: {str(e)}")
        
        return jsonify({
            'success': True,
            'is_following': is_following,
            'message': message,
            'followers_count': followers_count,
            'following_count': following_count
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/users/<int:user_id>/profile', methods=['GET'])
def get_user_profile_info(user_id):
    """Получение информации о профиле пользователя"""
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT username FROM users WHERE id = ?', (user_id,))
        user_data = cursor.fetchone()
        
        if not user_data:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пользователь не найден'
            }), 404
        
        conn.close()
        return jsonify({
            'success': True,
            'username': user_data[0]
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/users/<int:user_id>/followers', methods=['GET'])
def get_user_followers(user_id):
    """Получение подписчиков пользователя"""
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверяем, существует ли пользователь
        cursor.execute('SELECT id FROM users WHERE id = ?', (user_id,))
        if not cursor.fetchone():
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пользователь не найден'
            }), 404
        
        # Получаем параметры пагинации
        limit = int(request.args.get('limit', 20))
        start_index = int(request.args.get('start_index', 0))
        
        # Ограничиваем лимит
        limit = min(limit, 50)
        
        # Получаем подписчиков с количеством их подписчиков
        cursor.execute('''
            SELECT u.id, u.first_name, u.last_name, u.username, u.avatar_type, u.avatar_value, 
                   u.is_admin, u.is_verified, f.created_at,
                   (SELECT COUNT(*) FROM followers WHERE following_id = u.id) as followers_count
            FROM followers f
            JOIN users u ON f.follower_id = u.id
            WHERE f.following_id = ?
            ORDER BY f.created_at DESC
            LIMIT ? OFFSET ?
        ''', (user_id, limit, start_index))
        
        followers_data = cursor.fetchall()
        
        # Получаем общее количество подписчиков
        cursor.execute('SELECT COUNT(*) FROM followers WHERE following_id = ?', (user_id,))
        total_count = cursor.fetchone()[0]
        
        followers = []
        for follower_data in followers_data:
            followers.append({
                'id': follower_data[0],
                'first_name': follower_data[1],
                'last_name': follower_data[2],
                'username': follower_data[3],
                'avatar_type': follower_data[4],
                'avatar_value': follower_data[5],
                'is_admin': bool(follower_data[6]),
                'is_verified': bool(follower_data[7]),
                'followed_at': follower_data[8],
                'followers_count': follower_data[9],
                'full_name': f"{follower_data[1]} {follower_data[2]}".strip()
            })
        
        # Проверяем есть ли еще подписчики
        has_more = start_index + len(followers) < total_count
        
        conn.close()
        
        return jsonify({
            'success': True,
            'followers': followers,
            'has_more': has_more,
            'total_count': total_count
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/users/<int:user_id>/following', methods=['GET'])
def get_user_following(user_id):
    """Получение подписок пользователя"""
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверяем, существует ли пользователь
        cursor.execute('SELECT id FROM users WHERE id = ?', (user_id,))
        if not cursor.fetchone():
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пользователь не найден'
            }), 404
        
        # Получаем параметры пагинации
        limit = int(request.args.get('limit', 20))
        start_index = int(request.args.get('start_index', 0))
        
        # Ограничиваем лимит
        limit = min(limit, 50)
        
        # Получаем подписки с количеством их подписчиков
        cursor.execute('''
            SELECT u.id, u.first_name, u.last_name, u.username, u.avatar_type, u.avatar_value, 
                   u.is_admin, u.is_verified, f.created_at,
                   (SELECT COUNT(*) FROM followers WHERE following_id = u.id) as followers_count
            FROM followers f
            JOIN users u ON f.following_id = u.id
            WHERE f.follower_id = ?
            ORDER BY f.created_at DESC
            LIMIT ? OFFSET ?
        ''', (user_id, limit, start_index))
        
        following_data = cursor.fetchall()
        
        # Получаем общее количество подписок
        cursor.execute('SELECT COUNT(*) FROM followers WHERE follower_id = ?', (user_id,))
        total_count = cursor.fetchone()[0]
        
        following = []
        for following_item in following_data:
            following.append({
                'id': following_item[0],
                'first_name': following_item[1],
                'last_name': following_item[2],
                'username': following_item[3],
                'avatar_type': following_item[4],
                'avatar_value': following_item[5],
                'is_admin': bool(following_item[6]),
                'is_verified': bool(following_item[7]),
                'followed_at': following_item[8],
                'followers_count': following_item[9],
                'full_name': f"{following_item[1]} {following_item[2]}".strip()
            })
        
        # Проверяем есть ли еще подписки
        has_more = start_index + len(following) < total_count
        
        conn.close()
        
        return jsonify({
            'success': True,
            'following': following,
            'has_more': has_more,
            'total_count': total_count
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/users/<int:user_id>/posts', methods=['GET'])
def get_user_posts(user_id):
    """Получение постов пользователя"""
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверяем, существует ли пользователь
        cursor.execute('SELECT id FROM users WHERE id = ?', (user_id,))
        if not cursor.fetchone():
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пользователь не найден'
            }), 404
        
        # Получаем параметры пагинации
        limit = int(request.args.get('limit', 10))
        start_index = int(request.args.get('start_index', 0))
        
        # Ограничиваем лимит
        limit = min(limit, 50)
        
        # Получаем посты пользователя с информацией об авторе
        cursor.execute('''
            SELECT p.id, p.user_id, p.text, p.images, p.created_at,
                   u.avatar_type, u.avatar_value, u.first_name, u.last_name, u.is_admin, u.is_verified,
                   (SELECT COUNT(*) FROM comments WHERE post_id = p.id) as comment_count
            FROM posts p
            JOIN users u ON p.user_id = u.id
            WHERE p.user_id = ?
            ORDER BY p.created_at DESC
            LIMIT ? OFFSET ?
        ''', (user_id, limit, start_index))
        
        posts_data = cursor.fetchall()
        posts = []
        
        # Проверяем авторизацию для реакций
        current_user_id = None
        session_token = request.cookies.get('session_token')
        if session_token:
            current_user = get_user_by_session(session_token)
            if current_user:
                current_user_id = current_user['id']
        
        # ОПТИМИЗАЦИЯ: Получаем все реакции одним запросом вместо N+1
        post_ids = [post[0] for post in posts_data]
        reactions_dict = {}
        user_reactions_dict = {}
        
        if post_ids:
            # Получаем все реакции для всех постов одним запросом
            placeholders = ','.join(['?'] * len(post_ids))
            cursor.execute(f'''
                SELECT post_id, reaction_type, COUNT(*) as count
                FROM post_reactions
                WHERE post_id IN ({placeholders})
                GROUP BY post_id, reaction_type
            ''', post_ids)
            
            reactions_results = cursor.fetchall()
            for post_id, reaction_type, count in reactions_results:
                if post_id not in reactions_dict:
                    reactions_dict[post_id] = {'likes': 0, 'dislikes': 0}
                if reaction_type == 'like':
                    reactions_dict[post_id]['likes'] = count
                elif reaction_type == 'dislike':
                    reactions_dict[post_id]['dislikes'] = count
            
            # Получаем реакции пользователя одним запросом
            if current_user_id:
                cursor.execute(f'''
                    SELECT post_id, reaction_type
                    FROM post_reactions
                    WHERE post_id IN ({placeholders}) AND user_id = ?
                ''', post_ids + [current_user_id])
                
                user_reactions_results = cursor.fetchall()
                for post_id, reaction_type in user_reactions_results:
                    user_reactions_dict[post_id] = reaction_type
        
        for post_data in posts_data:
            # Получаем реакции из словаря вместо отдельных запросов
            post_id = post_data[0]
            reactions = reactions_dict.get(post_id, {'likes': 0, 'dislikes': 0})
            user_reaction = user_reactions_dict.get(post_id) if current_user_id else None
            
            # Обрабатываем медиафайлы
            media_data = json.loads(post_data[3]) if post_data[3] else []
            
            # Обратная совместимость: если старые данные - конвертируем в новый формат
            if media_data and isinstance(media_data, list) and len(media_data) > 0 and isinstance(media_data[0], str):
                media_data = [{'path': path, 'type': 'image'} for path in media_data]
            
            # Проверяем существование файлов изображений на сервере
            valid_media_data = []
            for media_item in media_data:
                if isinstance(media_item, dict) and 'path' in media_item:
                    media_path = media_item['path']
                    # Извлекаем имя файла из пути
                    if media_path.startswith('/static/images/'):
                        filename = media_path.replace('/static/images/', '')
                        filepath = os.path.join(UPLOAD_FOLDER_IMAGES, filename)
                        if os.path.exists(filepath):
                            valid_media_data.append(media_item)
                        else:
                            print(f"Изображение не найдено на сервере: {filepath}")
                    elif media_path.startswith('/static/videos/'):
                        filename = media_path.replace('/static/videos/', '')
                        filepath = os.path.join(UPLOAD_FOLDER_VIDEOS, filename)
                        if os.path.exists(filepath):
                            valid_media_data.append(media_item)
                        else:
                            print(f"Видео не найдено на сервере: {filepath}")
                    else:
                        # Если путь не начинается с /static/, добавляем как есть (может быть внешняя ссылка)
                        valid_media_data.append(media_item)
                else:
                    valid_media_data.append(media_item)
            
            media_data = valid_media_data
            
            author_name = f"{post_data[7]} {post_data[8]}" if post_data[8] else post_data[7]
            
            # Форматируем время для отображения
            time_formatted = format_time_for_display(post_data[4])
            
            posts.append({
                'id': post_data[0],
                'user_id': post_data[1],
                'author': author_name,
                'text': post_data[2],
                'media': media_data,
                'time': post_data[4],  # Оригинальное UTC время
                'time_formatted': time_formatted,  # Форматированное время для отображения
                'avatar_type': post_data[5],
                'avatar_value': post_data[6],
                'is_admin': bool(post_data[9]),
                'is_verified': bool(post_data[10]),
                'comment_count': post_data[11],
                'reactions': reactions,
                'user_reaction': user_reaction,
                'is_owner': current_user_id == post_data[1] if current_user_id else False
            })
        
        # Проверяем есть ли еще посты
        cursor.execute('SELECT COUNT(*) FROM posts WHERE user_id = ?', (user_id,))
        total_posts = cursor.fetchone()[0]
        has_more = start_index + len(posts) < total_posts
        
        conn.close()
        
        return jsonify({
            'success': True,
            'posts': posts,
            'has_more': has_more,
            'total_count': total_posts
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/sessions')
def get_user_sessions():
    """Получение всех активных сессий пользователя"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Неверная сессия'}), 401

    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT id, browser, browser_version, os, device_type, 
               is_current, last_activity, created_at, ip_address
        FROM sessions 
        WHERE user_id = ? AND expires_at > datetime('now')
        ORDER BY last_activity DESC
    ''', (user['id'],))
    
    sessions = cursor.fetchall()
    conn.close()
    
    session_list = []
    for session in sessions:
        # Форматируем название устройства
        device_name = "Неизвестное устройство"
        if session[1] and session[3]:  # browser и os
            device_name = f"{session[1]} • {session[3]}"
        
        session_list.append({
            'id': session[0],
            'device_name': device_name,
            'is_current': bool(session[5]),
            'last_activity': session[6],  # Передаем время как есть для обработки на фронтенде
            'details': f"{session[1] or 'Неизвестный браузер'} • {session[3] or 'Неизвестная ОС'}"
        })
    
    return jsonify({'success': True, 'sessions': session_list})

@app.route('/api/sessions/<int:session_id>/terminate', methods=['POST'])
def terminate_session(session_id):
    """Завершение конкретной сессии"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Неверная сессия'}), 401

    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    # Проверяем, что сессия принадлежит текущему пользователю
    cursor.execute('SELECT user_id FROM sessions WHERE id = ?', (session_id,))
    session_owner = cursor.fetchone()
    
    if not session_owner or session_owner[0] != user['id']:
        conn.close()
        return jsonify({'success': False, 'error': 'Сессия не найдена'}), 404
    
    # Удаляем сессию
    cursor.execute('DELETE FROM sessions WHERE id = ?', (session_id,))
    conn.commit()
    conn.close()
    
    return jsonify({'success': True, 'message': 'Сессия завершена'})

@app.route('/api/sessions/terminate-all', methods=['POST'])
def terminate_all_sessions():
    """Завершение всех сессий кроме текущей"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Неверная сессия'}), 401

    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    # Удаляем все сессии пользователя кроме текущей
    cursor.execute('''
        DELETE FROM sessions 
        WHERE user_id = ? AND session_token != ?
    ''', (user['id'], session_token))
    
    deleted_count = cursor.rowcount
    conn.commit()
    conn.close()
    
    return jsonify({
        'success': True, 
        'message': f'Завершено {deleted_count} сессий',
        'count': deleted_count
    })

@app.route('/api/change-password', methods=['POST'])
def change_password():
    """Смена пароля пользователя"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Неверная сессия'}), 401

    try:
        data = request.get_json()
        current_password = data.get('current_password', '')
        new_password = data.get('new_password', '')

        # Валидация данных
        if not current_password or not new_password:
            return jsonify({
                'success': False,
                'error': 'Текущий пароль и новый пароль обязательны'
            }), 400

        if len(new_password) < 6:
            return jsonify({
                'success': False,
                'error': 'Новый пароль должен содержать минимум 6 символов'
            }), 400

        if current_password == new_password:
            return jsonify({
                'success': False,
                'error': 'Новый пароль должен отличаться от текущего'
            }), 400

        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()

        # Получаем текущий хеш пароля
        cursor.execute('SELECT password_hash FROM users WHERE id = ?', (user['id'],))
        current_hash = cursor.fetchone()

        if not current_hash:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пользователь не найден'
            }), 404

        # Проверяем текущий пароль
        if not verify_password(current_password, current_hash[0]):
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Неверный текущий пароль'
            }), 400

        # Хешируем новый пароль
        new_password_hash = hash_password(new_password)

        # Обновляем пароль в базе данных
        cursor.execute('''
            UPDATE users 
            SET password_hash = ?
            WHERE id = ?
        ''', (new_password_hash, user['id']))

        conn.commit()
        conn.close()

        return jsonify({
            'success': True,
            'message': 'Пароль успешно изменен'
        })

    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

# ЭНДПОИНТЫ ДЛЯ АДМИН ПАНЕЛИ

def is_admin_user(user):
    """Проверка, является ли пользователь админом"""
    return user and user.get('is_admin', False)

def is_main_admin(user):
    """Проверка, является ли пользователь главным админом"""
    return user and user.get('email') == 'vermaxtj55@gmail.com'

@app.route('/api/admin/users/search', methods=['GET'])
def admin_search_users():
    """Поиск пользователей для админ панели"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    try:
        search_query = request.args.get('q', '').strip()
        if len(search_query) < 2:
            return jsonify({'success': True, 'users': []})

        # Убираем @ в начале если есть
        clean_query = search_query.lstrip('@')

        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Поиск с приоритетом:
        # 1. Точное совпадение username
        # 2. Username начинается с запроса
        # 3. Имя/фамилия начинается с запроса
        # 4. Email начинается с запроса
        # 5. Остальные совпадения
        cursor.execute('''
            SELECT id, first_name, last_name, username, email, avatar_type, avatar_value, is_admin, is_verified, created_at,
                   CASE 
                       WHEN username = ? THEN 1
                       WHEN username LIKE ? THEN 2
                       WHEN first_name LIKE ? OR last_name LIKE ? THEN 3
                       WHEN email LIKE ? THEN 4
                       ELSE 5
                   END as priority
            FROM users 
            WHERE username LIKE ? OR first_name LIKE ? OR last_name LIKE ? OR email LIKE ?
            ORDER BY priority ASC, is_admin DESC, username ASC
            LIMIT 20
        ''', (
            clean_query,                    # точное совпадение username
            f'{clean_query}%',             # username начинается с запроса
            f'{clean_query}%',             # имя начинается с запроса
            f'{clean_query}%',             # фамилия начинается с запроса
            f'{clean_query}%',             # email начинается с запроса
            f'%{clean_query}%',            # username содержит запрос
            f'%{clean_query}%',            # имя содержит запрос
            f'%{clean_query}%',            # фамилия содержит запрос
            f'%{clean_query}%'             # email содержит запрос
        ))
        
        users_data = cursor.fetchall()
        conn.close()
        
        users = []
        for user_data in users_data:
            users.append({
                'id': user_data[0],
                'first_name': user_data[1],
                'last_name': user_data[2],
                'username': user_data[3],
                'email': user_data[4],
                'avatar_type': user_data[5],
                'avatar_value': user_data[6],
                'is_admin': bool(user_data[7]),
                'is_verified': bool(user_data[8]),
                'created_at': user_data[9],
                'full_name': f"{user_data[1]} {user_data[2]}".strip()
            })
        
        return jsonify({'success': True, 'users': users})
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500


@app.route('/api/admin/users/<int:user_id>/toggle-admin', methods=['POST'])
def admin_toggle_user_admin(user_id):
    """Назначение/снятие админ прав (разрешено всем админам)"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Только админы могут назначать других админов'}), 403

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем информацию о целевом пользователе
        cursor.execute('SELECT username, email, is_admin FROM users WHERE id = ?', (user_id,))
        target_user = cursor.fetchone()
        
        if not target_user:
            conn.close()
            return jsonify({'success': False, 'error': 'Пользователь не найден'}), 404
        
        # Нельзя снять админ права с самого себя
        if target_user[1] == 'vermaxtj55@gmail.com':
            conn.close()
            return jsonify({'success': False, 'error': 'Нельзя изменить права главного админа'}), 400
        
        # Переключаем статус админа
        new_admin_status = not bool(target_user[2])
        cursor.execute('UPDATE users SET is_admin = ? WHERE id = ?', (new_admin_status, user_id))
        
        conn.commit()
        conn.close()
        
        action = 'назначен админом' if new_admin_status else 'снят с должности админа'
        return jsonify({
            'success': True,
            'message': f'Пользователь @{target_user[0]} {action}',
            'is_admin': new_admin_status
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/admin/posts/<post_id>/delete', methods=['DELETE'])
def admin_delete_post(post_id):
    """Удаление поста админом"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем информацию о посте
        cursor.execute('SELECT user_id, images, author_name FROM posts WHERE id = ?', (post_id,))
        post_data = cursor.fetchone()
        
        if not post_data:
            conn.close()
            return jsonify({'success': False, 'error': 'Пост не найден'}), 404
        
        # Удаляем связанные изображения
        if post_data[1]:
            try:
                images = json.loads(post_data[1])
                for image_data in images:
                    if isinstance(image_data, dict) and 'path' in image_data:
                        image_path = image_data['path']
                    else:
                        image_path = image_data  # Обратная совместимость
                    
                    if isinstance(image_path, str) and image_path.startswith('/static/'):
                        file_path = image_path[1:]  # Убираем первый слеш
                        if os.path.exists(file_path):
                            os.remove(file_path)
            except Exception as e:
                print(f"Error deleting images: {str(e)}")
        
        # Удаляем пост из базы данных
        cursor.execute('DELETE FROM posts WHERE id = ?', (post_id,))
        
        if cursor.rowcount == 0:
            conn.close()
            return jsonify({'success': False, 'error': 'Не удалось удалить пост'}), 500
        
        conn.commit()
        conn.close()
        
        # Отправляем уведомление об удалении поста через WebSocket
        try:
            broadcast_post_deletion(post_id)
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления об удалении поста админом: {str(e)}")
        
        return jsonify({
            'success': True,
            'message': f'Пост от {post_data[2]} удален админом',
            'post_id': post_id
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/admin/users/<int:user_id>/toggle-verified', methods=['POST'])
def admin_toggle_user_verified(user_id):
    """Назначение/снятие верификации пользователю (только для админов)"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем информацию о целевом пользователе
        cursor.execute('SELECT username, email, is_verified FROM users WHERE id = ?', (user_id,))
        target_user = cursor.fetchone()
        
        if not target_user:
            conn.close()
            return jsonify({'success': False, 'error': 'Пользователь не найден'}), 404
        
        # Переключаем статус верификации
        new_verified_status = not bool(target_user[2])
        cursor.execute('UPDATE users SET is_verified = ? WHERE id = ?', (new_verified_status, user_id))
        
        conn.commit()
        
        # Создаем уведомление пользователю о верификации или снятии верификации
        if new_verified_status:
            notification_content = json.dumps({
                'text': 'Поздравляем! Ваш аккаунт теперь верифицирован.',
                'admin_username': user['username']
            })
            create_notification(
                user_id,
                'verification',
                notification_content,
                '/settings',
                user['id'],
                conn
            )
        else:
            notification_content = json.dumps({
                'text': 'Ваш аккаунт больше не верифицирован.',
                'admin_username': user['username']
            })
            create_notification(
                user_id,
                'unverification',
                notification_content,
                '/settings',
                user['id'],
                conn
            )
        
        conn.close()
        
        action = 'верифицирован' if new_verified_status else 'лишен верификации'
        return jsonify({
            'success': True,
            'message': f'Пользователь @{target_user[0]} {action}',
            'is_verified': new_verified_status
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/admin/verified-users', methods=['GET'])
def admin_get_verified_users():
    """Получение списка всех верифицированных пользователей"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем список всех верифицированных пользователей
        cursor.execute('''
            SELECT u.id, u.first_name, u.last_name, u.username, u.email, 
                   u.avatar_type, u.avatar_value, u.is_admin, u.is_verified, u.created_at,
                   COUNT(DISTINCT p.id) as posts_count,
                   COUNT(DISTINCT f1.id) as followers_count,
                   COUNT(DISTINCT f2.id) as following_count
            FROM users u
            LEFT JOIN posts p ON u.id = p.user_id
            LEFT JOIN followers f1 ON u.id = f1.following_id
            LEFT JOIN followers f2 ON u.id = f2.follower_id
            WHERE u.is_verified = 1
            GROUP BY u.id, u.first_name, u.last_name, u.username, u.email, 
                     u.avatar_type, u.avatar_value, u.is_admin, u.is_verified, u.created_at
            ORDER BY u.created_at DESC
        ''')
        
        users_data = cursor.fetchall()
        conn.close()
        
        users = []
        for user_data in users_data:
            users.append({
                'id': user_data[0],
                'first_name': user_data[1],
                'last_name': user_data[2],
                'username': user_data[3],
                'email': user_data[4],
                'avatar_type': user_data[5],
                'avatar_value': user_data[6],
                'is_admin': bool(user_data[7]),
                'is_verified': bool(user_data[8]),
                'created_at': user_data[9],
                'full_name': f"{user_data[1]} {user_data[2]}".strip(),
                'stats': {
                    'posts_count': user_data[10],
                    'followers_count': user_data[11],
                    'following_count': user_data[12]
                }
            })
        
        return jsonify({'success': True, 'users': users})
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/admin/users', methods=['GET'])
def admin_get_users():
    """Получение списка всех пользователей для админ панели"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем список всех пользователей с дополнительной статистикой
        cursor.execute('''
            SELECT u.id, u.first_name, u.last_name, u.username, u.email, 
                   u.avatar_type, u.avatar_value, u.is_admin, u.is_verified, u.created_at,
                   COUNT(DISTINCT p.id) as posts_count,
                   COUNT(DISTINCT f1.id) as followers_count,
                   COUNT(DISTINCT f2.id) as following_count
            FROM users u
            LEFT JOIN posts p ON u.id = p.user_id
            LEFT JOIN followers f1 ON u.id = f1.following_id
            LEFT JOIN followers f2 ON u.id = f2.follower_id
            GROUP BY u.id, u.first_name, u.last_name, u.username, u.email, 
                     u.avatar_type, u.avatar_value, u.is_admin, u.is_verified, u.created_at
            ORDER BY u.is_admin DESC, u.created_at DESC
        ''')
        
        users_data = cursor.fetchall()
        conn.close()
        
        users = []
        for user_data in users_data:
            users.append({
                'id': user_data[0],
                'first_name': user_data[1],
                'last_name': user_data[2],
                'username': user_data[3],
                'email': user_data[4],
                'avatar_type': user_data[5],
                'avatar_value': user_data[6],
                'is_admin': bool(user_data[7]),
                'is_verified': bool(user_data[8]),
                'created_at': user_data[9],
                'full_name': f"{user_data[1]} {user_data[2]}".strip(),
                'stats': {
                    'posts_count': user_data[10],
                    'followers_count': user_data[11],
                    'following_count': user_data[12]
                }
            })
        
        return jsonify({'success': True, 'users': users})
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

# ЭНДПОИНТЫ ДЛЯ ПОСТОВ

def get_posts(sort_by='newest', current_user_id=None, include_reactions=True, limit=25, start_index=0):
    """Получение постов из базы данных с информацией о реакциях с поддержкой пагинации (ОПТИМИЗИРОВАНО)"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    try:
        # Получаем общее количество постов (можно кэшировать, но пока так)
        cursor.execute('SELECT COUNT(*) FROM posts')
        total_posts = cursor.fetchone()[0]
        
        # Если нет постов или start_index больше или равен total_posts, возвращаем пустой список и has_more=False
        if total_posts == 0 or start_index >= total_posts:
            return [], False
        
        # ОПТИМИЗАЦИЯ: Используем подзапросы вместо GROUP BY для лучшей производительности
        if sort_by == 'popular':
            # Для популярных постов используем подзапросы для подсчета реакций
            cursor.execute('''
                SELECT p.id, p.user_id, p.text, p.images, p.created_at, p.is_sensitive,
                       u.avatar_type, u.avatar_value, u.first_name, u.last_name, u.is_admin, u.is_verified,
                       (SELECT COUNT(*) FROM post_reactions pr WHERE pr.post_id = p.id AND pr.reaction_type = 'like') as like_count,
                       (SELECT COUNT(*) FROM post_reactions pr WHERE pr.post_id = p.id AND pr.reaction_type = 'dislike') as dislike_count,
                       (SELECT COUNT(*) FROM post_reactions pr WHERE pr.post_id = p.id AND pr.reaction_type = 'like') - 
                       (SELECT COUNT(*) FROM post_reactions pr WHERE pr.post_id = p.id AND pr.reaction_type = 'dislike') as popularity_score,
                       (SELECT COUNT(*) FROM comments c WHERE c.post_id = p.id) as comment_count
                FROM posts p
                JOIN users u ON p.user_id = u.id
                ORDER BY popularity_score DESC, p.created_at DESC
                LIMIT ? OFFSET ?
            ''', (limit, start_index))
        else:
            # Для обычной сортировки используем подзапросы
            cursor.execute('''
                SELECT p.id, p.user_id, p.text, p.images, p.created_at, p.is_sensitive,
                       u.avatar_type, u.avatar_value, u.first_name, u.last_name, u.is_admin, u.is_verified,
                       (SELECT COUNT(*) FROM comments c WHERE c.post_id = p.id) as comment_count
                FROM posts p
                JOIN users u ON p.user_id = u.id
                ORDER BY p.created_at {}
                LIMIT ? OFFSET ?
            '''.format('ASC' if sort_by == 'oldest' else 'DESC'), (limit, start_index))
        
        posts_data = cursor.fetchall()
        
        # ОПТИМИЗАЦИЯ: Получаем все реакции одним запросом вместо N+1
        post_ids = [post[0] for post in posts_data]
        reactions_dict = {}
        user_reactions_dict = {}
        
        if include_reactions and post_ids:
            # Получаем все реакции для всех постов одним запросом
            placeholders = ','.join(['?'] * len(post_ids))
            cursor.execute(f'''
                SELECT post_id, reaction_type, COUNT(*) as count
                FROM post_reactions
                WHERE post_id IN ({placeholders})
                GROUP BY post_id, reaction_type
            ''', post_ids)
            
            reactions_results = cursor.fetchall()
            for post_id, reaction_type, count in reactions_results:
                if post_id not in reactions_dict:
                    reactions_dict[post_id] = {'likes': 0, 'dislikes': 0}
                if reaction_type == 'like':
                    reactions_dict[post_id]['likes'] = count
                elif reaction_type == 'dislike':
                    reactions_dict[post_id]['dislikes'] = count
            
            # Получаем реакции пользователя одним запросом
            if current_user_id:
                cursor.execute(f'''
                    SELECT post_id, reaction_type
                    FROM post_reactions
                    WHERE post_id IN ({placeholders}) AND user_id = ?
                ''', post_ids + [current_user_id])
                
                user_reactions_results = cursor.fetchall()
                for post_id, reaction_type in user_reactions_results:
                    user_reactions_dict[post_id] = reaction_type
        
        posts = []
        for post_data in posts_data:
            post_id = post_data[0]
            
            # ОПТИМИЗАЦИЯ: Кэшируем JSON парсинг
            try:
                media_data = json.loads(post_data[3]) if post_data[3] else []
            except (json.JSONDecodeError, TypeError):
                media_data = []
            
            # Обратная совместимость: если старые данные - конвертируем в новый формат
            if media_data and isinstance(media_data, list) and len(media_data) > 0 and isinstance(media_data[0], str):
                # Старый формат: только пути к файлам
                media_data = [{'path': path, 'type': 'image'} for path in media_data]
            
            # Проверяем существование файлов изображений на сервере
            valid_media_data = []
            for media_item in media_data:
                if isinstance(media_item, dict) and 'path' in media_item:
                    media_path = media_item['path']
                    # Извлекаем имя файла из пути
                    if media_path.startswith('/static/images/'):
                        filename = media_path.replace('/static/images/', '')
                        filepath = os.path.join(UPLOAD_FOLDER_IMAGES, filename)
                        if os.path.exists(filepath):
                            valid_media_data.append(media_item)
                        else:
                            print(f"Изображение не найдено на сервере: {filepath}")
                    elif media_path.startswith('/static/videos/'):
                        filename = media_path.replace('/static/videos/', '')
                        filepath = os.path.join(UPLOAD_FOLDER_VIDEOS, filename)
                        if os.path.exists(filepath):
                            valid_media_data.append(media_item)
                        else:
                            print(f"Видео не найдено на сервере: {filepath}")
                    else:
                        # Если путь не начинается с /static/, добавляем как есть (может быть внешняя ссылка)
                        valid_media_data.append(media_item)
                else:
                    valid_media_data.append(media_item)
            
            media_data = valid_media_data
            
            # Формируем имя автора из first_name и last_name
            author_name = f"{post_data[8]} {post_data[9]}" if post_data[9] else post_data[8]
            
            # Форматируем время для отображения
            time_formatted = format_time_for_display(post_data[4])
            
            post = {
                'id': post_id,
                'user_id': post_data[1],
                'author': author_name,
                'text': post_data[2],
                'media': media_data,
                'time': post_data[4],  # Оригинальное UTC время
                'time_formatted': time_formatted,  # Форматированное время для отображения
                'is_sensitive': bool(post_data[5]),
                'avatar_type': post_data[6],
                'avatar_value': post_data[7],
                'is_admin': bool(post_data[10]),
                'is_verified': bool(post_data[11]),
                'is_owner': current_user_id == post_data[1] if current_user_id else False
            }
            
            # Для популярных постов добавляем информацию о популярности
            if sort_by == 'popular' and len(post_data) > 12:
                post['like_count'] = post_data[12]
                post['dislike_count'] = post_data[13]
                post['popularity_score'] = post_data[14]
                post['comment_count'] = post_data[15]
            else:
                # Для остальных постов добавляем количество комментариев
                post['comment_count'] = post_data[12] if len(post_data) > 12 else 0
            
            # Добавляем информацию о реакциях если нужно (из кэша)
            if include_reactions:
                post['reactions'] = reactions_dict.get(post_id, {'likes': 0, 'dislikes': 0})
                post['user_reaction'] = user_reactions_dict.get(post_id) if current_user_id else None
            
            posts.append(post)
        
        # Проверяем, есть ли еще посты
        has_more = (start_index + len(posts)) < total_posts
        
        return posts, has_more
        
    except Exception as e:
        print(f"Error in get_posts: {str(e)}")  # Логирование ошибки для отладки
        return [], False
    finally:
        conn.close()

@app.route('/')
def index():
    return render_template('index.html')

@app.errorhandler(404)
def page_not_found(e):
    """Обработчик 404 ошибки"""
    return render_template('404.html'), 404

@app.route('/login')
def login_page():
    """Страница входа"""
    return render_template('login.html')

@app.route('/register')
def register_page():
    """Страница регистрации"""
    return render_template('register.html')

@app.route('/messages')
def messages_page():
    """Страница мессенджера"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return redirect('/login')
    
    user = get_user_by_session(session_token)
    if not user:
        return redirect('/login')
    
    # Получаем параметр user для автоматического открытия чата
    target_user_id = request.args.get('user')
    
    return render_template('messages.html', user=user, target_user_id=target_user_id)

@app.route('/api/docs')
def api_docs():
    """Render the API documentation page"""
    return render_template('api_doc.html')

@app.route('/posts', methods=['GET', 'POST'])
def posts():
    if request.method == 'POST':
        session_token = request.cookies.get('session_token')
        if not session_token:
            return jsonify({
                'success': False,
                'error': 'Необходима авторизация для создания постов'
            }), 401
        user = get_user_by_session(session_token)
        if not user:
            return jsonify({
                'success': False,
                'error': 'Сессия недействительна'
            }), 401
        
        # Проверка ограничения по времени и обновление last_post_time
        conn = sqlite3.connect('kposts.db', timeout=10)  # Add timeout to handle locking
        cursor = conn.cursor()
        try:
            cursor.execute('SELECT last_post_time FROM users WHERE id = ?', (user['id'],))
            result = cursor.fetchone()
            now = datetime.utcnow()
            if result and result[0]:
                try:
                    last_post_time = datetime.strptime(result[0], '%Y-%m-%d %H:%M:%S')
                    time_diff = (now - last_post_time).total_seconds()
                    
                    # Проверка на разумную разницу во времени (если разница больше 24 часов, то скорее всего проблема с часовыми поясами)
                    if time_diff > 86400:  # 24 часа в секундах
                        print(f"Large time difference detected for user {user['id']}: {time_diff} seconds, resetting last_post_time")
                        # Сбрасываем время последнего поста
                        cursor.execute('UPDATE users SET last_post_time = NULL WHERE id = ?', (user['id'],))
                        conn.commit()
                    elif time_diff < 15 and not is_admin_user(user):
                        return jsonify({
                            'success': False,
                            'error': 'Можно создавать пост не чаще одного раза в 15 секунд'
                        }), 429
                except ValueError as e:
                    print(f"Error parsing last_post_time: {str(e)}, resetting for user {user['id']}")
                    # Сбрасываем некорректное время
                    cursor.execute('UPDATE users SET last_post_time = NULL WHERE id = ?', (user['id'],))
                    conn.commit()
            
            # Обновляем last_post_time
            try:
                cursor.execute('UPDATE users SET last_post_time = ? WHERE id = ?', 
                             (now.strftime('%Y-%m-%d %H:%M:%S'), user['id']))
                conn.commit()
            except sqlite3.OperationalError as e:
                print(f"Database error during last_post_time update: {str(e)}")
                return jsonify({
                    'success': False,
                    'error': f'Ошибка базы данных при обновлении времени: {str(e)}'
                }), 500
        except sqlite3.OperationalError as e:
            print(f"Database error during rate limit check: {str(e)}")
            return jsonify({
                'success': False,
                'error': f'Ошибка базы данных: {str(e)}'
            }), 500
        finally:
            conn.close()

        # Обработка поста
        try:
            text = request.form.get('postText', '').strip()
            media_files = request.files.getlist('mediaFiles')
            
            if not text:
                return jsonify({
                    'success': False,
                    'error': 'Текст поста обязателен'
                }), 400
            
            media_list = []
            for media_file in media_files:
                if media_file and allowed_file(media_file.filename):
                    try:
                        # Проверяем размер файла перед обработкой
                        file_size = len(media_file.read())
                        media_file.seek(0)  # Возвращаем указатель в начало
                        
                        if file_size > MAX_CONTENT_LENGTH:
                            return jsonify({
                                'success': False,
                                'error': f'Файл слишком большой (максимум {MAX_CONTENT_LENGTH // 1024 // 1024}MB)'
                            }), 413
                        
                        media_info, error = save_media_file(media_file)
                        if media_info:
                            media_list.append(media_info)
                        else:
                            print(f"Failed to save media file: {media_file.filename} - {error}")
                            return jsonify({
                                'success': False,
                                'error': error
                            }), 400
                    except Exception as e:
                        print(f"Error processing media file {media_file.filename}: {str(e)}")
                        return jsonify({
                            'success': False,
                            'error': f'Ошибка сохранения файла: {str(e)}'
                        }), 500

            def generate_post_id(length=10, min_upper=4):
                chars = string.ascii_letters + string.digits
                uppers = random.choices(string.ascii_uppercase, k=min_upper)
                rest = random.choices(chars, k=length - min_upper)
                id_chars = uppers + rest
                random.shuffle(id_chars)
                return ''.join(id_chars)
            
            post_id = generate_post_id()
            current_time = get_utc_time()
            
            conn = sqlite3.connect('kposts.db', timeout=10)
            cursor = conn.cursor()
            try:
                # Формируем имя автора
                author_name = f"{user['first_name']} {user['last_name']}" if user['last_name'] else user['first_name']
                
                cursor.execute('''
                    INSERT INTO posts (id, user_id, text, images, created_at, author_name)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (post_id, user['id'], text, json.dumps(media_list), current_time, author_name))
                conn.commit()
            except sqlite3.OperationalError as e:
                print(f"Database error during post insertion: {str(e)}")
                return jsonify({
                    'success': False,
                    'error': f'Ошибка базы данных при создании поста: {str(e)}'
                }), 500
            finally:
                conn.close()
            
            post = {
                'id': post_id,
                'user_id': user['id'],
                'author': author_name,
                'text': text,
                'media': media_list,
                'time': current_time,
                'avatar_type': user['avatar_type'],
                'avatar_value': user['avatar_value'],
                'is_owner': True
            }
            
            # Отправляем новый пост через WebSocket
            try:
                broadcast_new_post(post)
            except Exception as e:
                print(f"Ошибка отправки WebSocket уведомления: {str(e)}")
            
            return jsonify({
                'success': True,
                'message': 'Пост успешно опубликован',
                'post': post
            }), 201
        except Exception as e:
            print(f"Error in post creation: {str(e)}")
            return jsonify({
                'success': False,
                'error': f'Ошибка сервера: {str(e)}'
            }), 500
    elif request.method == 'GET':
        sort_by = request.args.get('sort', 'newest')
        start_index = request.args.get('start_index', '0')
        
        # Проверяем допустимые значения сортировки
        if sort_by not in ['newest', 'oldest', 'popular']:
            sort_by = 'newest'  # Используем значение по умолчанию для недопустимых значений
        
        try:
            start_index = int(start_index)
            if start_index < 0:
                raise ValueError("start_index должен быть неотрицательным")
        except ValueError:
            return jsonify({
                'success': False,
                'error': 'Неверный формат start_index'
            }), 400
        
        # Проверяем авторизацию пользователя для определения владения постами
        session_token = request.cookies.get('session_token')
        current_user_id = None
        
        if session_token:
            user = get_user_by_session(session_token)
            if user:
                current_user_id = user['id']
        
        posts, has_more = get_posts(sort_by=sort_by, current_user_id=current_user_id, limit=25, start_index=start_index)
        return jsonify({
            'success': True,
            'posts': posts,
            'start_index': start_index,
            'limit': 25,
            'has_more': has_more
        })

@app.route('/posts/<post_id>')
def view_post(post_id):
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor() 
    
    cursor.execute('''
        SELECT p.id, p.user_id, p.text, p.images, p.created_at, p.is_sensitive,
               u.avatar_type, u.avatar_value, u.first_name, u.last_name, u.is_admin, u.is_verified
        FROM posts p
        JOIN users u ON p.user_id = u.id
        WHERE p.id = ?
    ''', (post_id,))
    
    post_data = cursor.fetchone()
    conn.close()
    
    if post_data:
        media_data = json.loads(post_data[3]) if post_data[3] else []
        
        # Обратная совместимость: если старые данные - конвертируем в новый формат
        if media_data and isinstance(media_data, list) and len(media_data) > 0 and isinstance(media_data[0], str):
            # Старый формат: только пути к файлам
            media_data = [{'path': path, 'type': 'image'} for path in media_data]
        
        # Проверяем существование файлов изображений на сервере
        valid_media_data = []
        for media_item in media_data:
            if isinstance(media_item, dict) and 'path' in media_item:
                media_path = media_item['path']
                # Извлекаем имя файла из пути
                if media_path.startswith('/static/images/'):
                    filename = media_path.replace('/static/images/', '')
                    filepath = os.path.join(UPLOAD_FOLDER_IMAGES, filename)
                    if os.path.exists(filepath):
                        valid_media_data.append(media_item)
                    else:
                        print(f"Изображение не найдено на сервере: {filepath}")
                elif media_path.startswith('/static/videos/'):
                    filename = media_path.replace('/static/videos/', '')
                    filepath = os.path.join(UPLOAD_FOLDER_VIDEOS, filename)
                    if os.path.exists(filepath):
                        valid_media_data.append(media_item)
                    else:
                        print(f"Видео не найдено на сервере: {filepath}")
                else:
                    # Если путь не начинается с /static/, добавляем как есть (может быть внешняя ссылка)
                    valid_media_data.append(media_item)
            else:
                valid_media_data.append(media_item)
        
        media_data = valid_media_data
        
        # Формируем имя автора из first_name и last_name
        first_name = post_data[8] or ""
        last_name = post_data[9] or ""
        author_name = f"{first_name} {last_name}".strip() if first_name or last_name else "Гость"
        
        # Обратная совместимость: создаем images из media
        images_data = []
        if media_data:
            for media in media_data:
                if isinstance(media, dict) and media.get('type') == 'image':
                    images_data.append(media['path'])
                elif isinstance(media, str):
                    images_data.append(media)
        
        post = {
            'id': post_data[0],
            'user_id': post_data[1],
            'author': author_name,
            'text': post_data[2],
            'media': media_data,
            'images': images_data,  # Для обратной совместимости
            'time': post_data[4],
            'is_sensitive': bool(post_data[5]),
            'avatar_type': post_data[6],
            'avatar_value': post_data[7],
            'is_admin': bool(post_data[10]),
            'is_verified': bool(post_data[11])
        }
        return render_template('view_post.html', post=post)
    
    return render_template('error_404.html'), 404

# Простой кэш для COUNT запросов (TTL 30 секунд)
_posts_count_cache = {'count': 0, 'timestamp': 0}
CACHE_TTL = 30  # секунд

@app.route('/api/posts/count')
def get_posts_count():
    """Получение общего количества постов (с кэшированием)"""
    try:
        import time
        current_time = time.time()
        
        # Проверяем кэш
        if current_time - _posts_count_cache['timestamp'] < CACHE_TTL:
            return jsonify({
                'success': True,
                'count': _posts_count_cache['count']
            })
        
        # Обновляем кэш
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT COUNT(*) FROM posts')
        count = cursor.fetchone()[0]
        conn.close()
        
        _posts_count_cache['count'] = count
        _posts_count_cache['timestamp'] = current_time
        
        return jsonify({
            'success': True,
            'count': count
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': 'Ошибка чтения базы данных',
            'count': _posts_count_cache.get('count', 0)
        }), 500

@app.route('/api/posts/<post_id>/edit', methods=['PUT'])
def edit_post(post_id):
    """Редактирование поста (только автор может редактировать)"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация для редактирования постов'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        # Проверяем, существует ли пост и принадлежит ли он текущему пользователю
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT user_id, images FROM posts WHERE id = ?', (post_id,))
        post_data = cursor.fetchone()
        
        if not post_data:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пост не найден'
            }), 404
        
        if post_data[0] != user['id']:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Вы можете редактировать только свои посты'
            }), 403
        
        # Получаем новые данные
        data = request.get_json()
        new_text = data.get('text', '').strip()
        
        if not new_text:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Текст поста не может быть пустым'
            }), 400
        
        # Обновляем пост
        cursor.execute('''
            UPDATE posts 
            SET text = ?
            WHERE id = ? AND user_id = ?
        ''', (new_text, post_id, user['id']))
        
        conn.commit()
        conn.close()
        
        # Отправляем уведомление об обновлении поста через WebSocket
        try:
            broadcast_post_update(post_id, {'text': new_text})
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления об обновлении поста: {str(e)}")
        
        return jsonify({
            'success': True,
            'message': 'Пост успешно обновлен',
            'post_id': post_id,
            'new_text': new_text
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/delete', methods=['DELETE'])
def delete_post(post_id):
    """Удаление поста (только автор может удалить)"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация для удаления постов'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        # Проверяем, существует ли пост и принадлежит ли он текущему пользователю
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT user_id, images FROM posts WHERE id = ?', (post_id,))
        post_data = cursor.fetchone()
        
        if not post_data:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пост не найден'
            }), 404
        
        if post_data[0] != user['id']:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Вы можете удалять только свои посты'
            }), 403
        
        # Удаляем связанные изображения
        if post_data[1]:
            try:
                images = json.loads(post_data[1])
                for image_data in images:
                    if isinstance(image_data, dict) and 'path' in image_data:
                        image_path = image_data['path']
                    else:
                        image_path = image_data  # Обратная совместимость
                    
                    if isinstance(image_path, str) and image_path.startswith('/static/'):
                        file_path = image_path[1:]  # Убираем первый слеш
                        if os.path.exists(file_path):
                            os.remove(file_path)
            except Exception as e:
                print(f"Error deleting images: {str(e)}")
        
        # Удаляем пост из базы данных
        cursor.execute('DELETE FROM posts WHERE id = ? AND user_id = ?', (post_id, user['id']))
        
        if cursor.rowcount == 0:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Не удалось удалить пост'
            }), 500
        
        conn.commit()
        conn.close()
        
        # Отправляем уведомление об удалении поста через WebSocket
        try:
            broadcast_post_deletion(post_id)
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления об удалении поста: {str(e)}")
        
        return jsonify({
            'success': True,
            'message': 'Пост успешно удален',
            'post_id': post_id
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/owner')
def check_post_owner(post_id):
    """Проверка, является ли текущий пользователь автором поста"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'is_owner': False,
            'error': 'Не авторизован'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'is_owner': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('SELECT user_id FROM posts WHERE id = ?', (post_id,))
        post_data = cursor.fetchone()
        conn.close()
        
        if not post_data:
            return jsonify({
                'success': False,
                'is_owner': False,
                'error': 'Пост не найден'
            }), 404
        
        is_owner = post_data[0] == user['id']
        
        return jsonify({
            'success': True,
            'is_owner': is_owner,
            'user_id': user['id'],
            'post_owner_id': post_data[0]
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'is_owner': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/like', methods=['POST'])
def like_post(post_id):
    """Лайкнуть пост"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация для лайков'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        success, message = set_post_reaction(post_id, user['id'], 'like')
        
        if not success:
            return jsonify({
                'success': False,
                'error': message
            }), 400
        
        # Получаем обновленную статистику
        reactions = get_post_reactions(post_id)
        user_reaction = get_user_reaction(post_id, user['id'])
        
        # Отправляем обновление через WebSocket
        try:
            broadcast_reaction_update(post_id, reactions, user_reaction)
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления о реакции: {str(e)}")
        
        return jsonify({
            'success': True,
            'message': f'Лайк {message}',
            'action': message,
            'reactions': reactions,
            'user_reaction': user_reaction
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/dislike', methods=['POST'])
def dislike_post(post_id):
    """Дизлайкнуть пост"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация для дизлайков'
        }), 401
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    try:
        success, message = set_post_reaction(post_id, user['id'], 'dislike')
        if not success:
            return jsonify({
                'success': False,
                'error': message
            }), 400
        # Получаем обновленную статистику
        reactions = get_post_reactions(post_id)
        user_reaction = get_user_reaction(post_id, user['id'])
        # Получаем автора поста
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM posts WHERE id = ?', (post_id,))
        row = cursor.fetchone()
        if row:
            post_author_id = row[0]
            if post_author_id != user['id']:
                notification_content = json.dumps({
                    'post_id': post_id,
                    'text': f"@{user['username']} дизлайкнул ваш пост"
                })
                create_notification(
                    post_author_id,
                    'new_dislike',
                    notification_content,
                    f"/posts/{post_id}",
                    user['id'],
                    conn
                )
        conn.close()
        
        # Отправляем обновление через WebSocket
        try:
            broadcast_reaction_update(post_id, reactions, user_reaction)
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления о реакции: {str(e)}")
        
        return jsonify({
            'success': True,
            'message': f'Дизлайк {message}',
            'action': message,
            'reactions': reactions,
            'user_reaction': user_reaction
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/reaction', methods=['DELETE'])
def remove_reaction(post_id):
    """Удалить реакцию с поста"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        success = remove_post_reaction(post_id, user['id'])
        
        if not success:
            return jsonify({
                'success': False,
                'error': 'Реакция не найдена'
            }), 404
        
        # Получаем обновленную статистику
        reactions = get_post_reactions(post_id)
        
        # Отправляем обновление через WebSocket
        try:
            broadcast_reaction_update(post_id, reactions, None)
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления о реакции: {str(e)}")
        
        return jsonify({
            'success': True,
            'message': 'Реакция удалена',
            'reactions': reactions,
            'user_reaction': None
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/reactions', methods=['GET'])
def get_reactions(post_id):
    """Получить статистику реакций для поста"""
    try:
        # Получаем статистику
        reactions = get_post_reactions(post_id)
        
        # Если пользователь авторизован, получаем его реакцию
        user_reaction = None
        session_token = request.cookies.get('session_token')
        if session_token:
            user = get_user_by_session(session_token)
            if user:
                user_reaction = get_user_reaction(post_id, user['id'])
        
        return jsonify({
            'success': True,
            'reactions': reactions,
            'user_reaction': user_reaction
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/reactions/users', methods=['GET'])
def get_reaction_users(post_id):
    """Получить пользователей, которые поставили реакции на пост"""
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем пользователей с их реакциями
        cursor.execute('''
            SELECT u.username, u.first_name, u.last_name, u.avatar_type, u.avatar_value, 
                   pr.reaction_type, pr.created_at
            FROM post_reactions pr
            JOIN users u ON pr.user_id = u.id
            WHERE pr.post_id = ?
            ORDER BY pr.created_at DESC
        ''', (post_id,))
        
        results = cursor.fetchall()
        conn.close()
        
        users = []
        for row in results:
            users.append({
                'username': row[0],
                'first_name': row[1],
                'last_name': row[2],
                'avatar_type': row[3],
                'avatar_value': row[4],
                'reaction_type': row[5],
                'created_at': row[6]
            })
        
        return jsonify({
            'success': True,
            'users': users
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

def save_media_file(media_file):
    """Сохранение изображения или видео с проверкой размера"""
    if not media_file or not allowed_file(media_file.filename):
        print(f"File not allowed: {media_file.filename if media_file else 'None'}")
        return None, "Неподдерживаемый тип файла"
    
    file_type = get_file_type(media_file.filename)
    if not file_type:
        print(f"File type not determined: {media_file.filename}")
        return None, "Неподдерживаемый тип файла"
    
    # Проверяем размер файла
    file_size = len(media_file.read())
    media_file.seek(0)  # Возвращаем указатель в начало
    
    print(f"Processing file: {media_file.filename}, type: {file_type}, size: {file_size} bytes ({file_size // 1024 // 1024}MB)")
    
    # Дополнительная проверка размера файла
    if file_size > MAX_CONTENT_LENGTH:
        print(f"File too large: {file_size} bytes > {MAX_CONTENT_LENGTH} bytes")
        return None, f"Файл слишком большой (максимум {MAX_CONTENT_LENGTH // 1024 // 1024}MB)"
    
    if file_type == 'image' and file_size > MAX_IMAGE_SIZE:
        print(f"Image too large: {file_size} bytes > {MAX_IMAGE_SIZE} bytes")
        return None, f"Изображение слишком большое (максимум {MAX_IMAGE_SIZE // 1024 // 1024}MB)"
    elif file_type == 'video' and file_size > MAX_VIDEO_SIZE:
        print(f"Video too large: {file_size} bytes > {MAX_VIDEO_SIZE} bytes")
        return None, f"Видео слишком большое (максимум {MAX_VIDEO_SIZE // 1024 // 1024}MB)"
    
    # Генерируем безопасное имя файла
    filename = secure_filename(media_file.filename)
    random_prefix = ''.join(random.choices(string.ascii_letters + string.digits, k=10))
    filename = f"{random_prefix}_{filename}"
    
    # Определяем папку для сохранения
    if file_type == 'image':
        folder = app.config['UPLOAD_FOLDER_IMAGES']
        web_path = f'/static/images/{filename}'
    else:
        folder = app.config['UPLOAD_FOLDER_VIDEOS']
        web_path = f'/static/videos/{filename}'
    
    filepath = os.path.join(folder, filename)
    
    # Сохраняем файл
    try:
        print(f"💾 Сохраняем {file_type} файл: {filename}")
        print(f"📁 Путь к файлу: {filepath}")
        print(f"🌐 Веб-путь: {web_path}")
        
        media_file.save(filepath)
        
        # Проверяем, что файл действительно создан
        if not os.path.exists(filepath):
            print(f"❌ Файл не найден после сохранения: {filepath}")
            return None, f"Ошибка: файл не был создан"
        
        # Проверяем размер сохраненного файла
        saved_file_size = os.path.getsize(filepath)
        print(f"✅ Файл успешно сохранен: {filepath}")
        print(f"📏 Размер файла: {saved_file_size} байт (ожидалось: {file_size} байт)")
        
        # Проверяем, что файл не пустой
        if saved_file_size == 0:
            print(f"❌ Файл пустой: {filepath}")
            try:
                os.remove(filepath)
            except:
                pass
            return None, "Ошибка: файл не был сохранен корректно (пустой файл)"
        
        # Для изображений проверяем валидность файла (как в соцсетях - пытаемся открыть и декодировать)
        if file_type == 'image':
            try:
                # Пытаемся открыть изображение с помощью PIL (как делают соцсети)
                try:
                    from PIL import Image
                    from io import BytesIO
                    
                    # Увеличиваем лимит PIL для больших изображений (до 10000x10000 = 100M пикселей)
                    # Это предотвращает ошибку "decompression bomb" для валидных изображений
                    Image.MAX_IMAGE_PIXELS = 100000000  # 100 миллионов пикселей (10000x10000)
                    
                    # Читаем файл
                    with open(filepath, 'rb') as f:
                        image_data = f.read()
                    
                    # Пытаемся открыть изображение (как делают соцсети - полностью декодируем)
                    try:
                        # Первая проверка - открываем и верифицируем
                        img = Image.open(BytesIO(image_data))
                        img.verify()  # Проверяет целостность файла без загрузки данных
                        
                        # Вторая проверка - открываем снова и загружаем данные (verify() закрывает изображение)
                        img = Image.open(BytesIO(image_data))
                        
                        # КРИТИЧЕСКАЯ ПРОВЕРКА: пытаемся полностью декодировать изображение
                        # Это гарантирует, что файл не просто имеет правильный заголовок, но и полностью валиден
                        img.load()  # Загружает все данные изображения в память
                        
                        # Получаем информацию об изображении
                        width, height = img.size
                        format_name = img.format
                        mode = img.mode
                        
                        # Проверяем минимальные и максимальные размеры
                        if width == 0 or height == 0:
                            raise ValueError("Изображение имеет нулевой размер")
                        
                        if width > 10000 or height > 10000:
                            raise ValueError(f"Изображение слишком большое: {width}x{height}")
                        
                        # ТРЕТЬЯ ПРОВЕРКА: Пытаемся пересохранить изображение во временный буфер
                        # Это окончательно гарантирует, что изображение действительно рабочее
                        # (как делают соцсети - они конвертируют изображения)
                        temp_buffer = BytesIO()
                        try:
                            # Сохраняем изображение для проверки (как делают соцсети)
                            # Просто сохраняем в PNG для универсальности - это гарантирует, что изображение рабочее
                            save_format = 'PNG'
                            
                            # Конвертируем изображение в поддерживаемый формат, если нужно
                            if mode == 'P':
                                # Палитра - конвертируем в RGBA для корректного сохранения
                                img = img.convert('RGBA')
                            elif mode == 'LA':
                                # Grayscale with alpha - конвертируем в RGBA
                                img = img.convert('RGBA')
                            
                            # Сохраняем во временный буфер в формате PNG
                            # PNG поддерживает все режимы и гарантирует, что изображение действительно рабочее
                            img.save(temp_buffer, format='PNG', optimize=True)
                            temp_buffer.seek(0)
                            
                            # Пытаемся открыть и проверить пересохраненное изображение
                            test_img = Image.open(temp_buffer)
                            test_img.verify()
                            # Загружаем данные для полной проверки
                            test_img = Image.open(temp_buffer)
                            test_img.load()
                            test_img.close()
                            
                        except Exception as save_error:
                            error_msg = str(save_error)
                            error_type = type(save_error).__name__
                            print(f"❌ Ошибка при пересохранении изображения: {error_msg}")
                            
                            # Преобразуем ошибку сохранения в понятное сообщение
                            if "cannot write" in error_msg.lower() or "cannot save" in error_msg.lower():
                                raise ValueError("Изображение не может быть обработано. Файл может быть поврежден.")
                            elif "memory" in error_msg.lower():
                                raise ValueError("Изображение слишком большое для обработки. Пожалуйста, уменьшите размер изображения.")
                            else:
                                raise ValueError("Изображение повреждено и не может быть обработано.")
                        finally:
                            temp_buffer.close()
                        
                        # Закрываем исходное изображение
                        img.close()
                        
                        print(f"✅ Изображение валидно и рабочее ({format_name}, {width}x{height}, {mode}): {filepath}")
                        
                    except Exception as img_error:
                        error_msg = str(img_error)
                        error_type = type(img_error).__name__
                        print(f"❌ Ошибка при декодировании изображения: {error_msg}")
                        print(f"📄 Тип ошибки: {error_type}")
                        
                        # Преобразуем технические ошибки в понятные сообщения для пользователя
                        user_friendly_error = None
                        
                        # Проверяем на различные типы ошибок
                        if "decompression bomb" in error_msg.lower() or "exceeds limit" in error_msg.lower():
                            user_friendly_error = "Изображение слишком большое. Максимальный размер: 10000x10000 пикселей. Пожалуйста, уменьшите размер изображения."
                        elif "cannot identify image file" in error_msg.lower() or "cannot open" in error_msg.lower():
                            user_friendly_error = "Файл не является изображением или поврежден. Пожалуйста, выберите другой файл."
                        elif "truncated" in error_msg.lower():
                            user_friendly_error = "Изображение повреждено или не загружено полностью. Пожалуйста, попробуйте загрузить файл снова."
                        elif "cannot read" in error_msg.lower():
                            user_friendly_error = "Не удалось прочитать изображение. Файл может быть поврежден или иметь неподдерживаемый формат."
                        elif "bad image" in error_msg.lower():
                            user_friendly_error = "Изображение повреждено. Пожалуйста, выберите другой файл."
                        elif "zero-size" in error_msg.lower() or "нулевой размер" in error_msg.lower():
                            user_friendly_error = "Изображение имеет нулевой размер. Пожалуйста, выберите другое изображение."
                        elif "too large" in error_msg.lower() or "слишком большое" in error_msg.lower():
                            user_friendly_error = "Изображение слишком большое. Максимальный размер: 10000x10000 пикселей."
                        elif "OSError" in error_type or "IOError" in error_type:
                            user_friendly_error = "Не удалось открыть изображение. Файл может быть поврежден или иметь неподдерживаемый формат."
                        elif "ValueError" in error_type:
                            if "size" in error_msg.lower():
                                user_friendly_error = "Изображение имеет недопустимый размер. Пожалуйста, выберите другое изображение."
                            else:
                                user_friendly_error = "Изображение повреждено или имеет недопустимый формат."
                        else:
                            # Общее сообщение для неизвестных ошибок
                            user_friendly_error = "Изображение повреждено или не может быть открыто. Пожалуйста, выберите другой файл."
                        
                        try:
                            os.remove(filepath)
                        except Exception as remove_error:
                            print(f"⚠️ Не удалось удалить файл: {remove_error}")
                        
                        return None, user_friendly_error
                    
                except ImportError:
                    # Если PIL не установлен, используем более простую проверку
                    print("⚠️ PIL/Pillow не установлен, используем базовую проверку")
                    with open(filepath, 'rb') as f:
                        header = f.read(16)
                    
                    # Базовая проверка магических байтов
                    is_valid_image = False
                    if (header.startswith(b'\x89PNG\r\n\x1a\n') or 
                        header.startswith(b'\xff\xd8\xff') or
                        header.startswith(b'GIF8') or
                        (header.startswith(b'RIFF') and len(header) >= 12 and header[8:12] == b'WEBP') or
                        header.startswith(b'BM')):
                        is_valid_image = True
                    
                    if not is_valid_image:
                        print(f"❌ Файл не является валидным изображением: {filepath}")
                        try:
                            os.remove(filepath)
                        except Exception as remove_error:
                            print(f"⚠️ Не удалось удалить файл: {remove_error}")
                        return None, "Ошибка: файл не является валидным изображением. Установите Pillow для полной проверки."
                    
                    print(f"✅ Базовая проверка пройдена: {filepath}")
                    
            except Exception as e:
                error_msg = str(e)
                error_type = type(e).__name__
                print(f"❌ Критическая ошибка при проверке изображения: {error_msg}")
                print(f"📄 Тип ошибки: {error_type}")
                
                # Преобразуем критическую ошибку в понятное сообщение
                user_friendly_error = None
                
                if "ImportError" in error_type or "ModuleNotFoundError" in error_type:
                    user_friendly_error = "Ошибка сервера: не установлена библиотека для обработки изображений. Обратитесь к администратору."
                elif "PermissionError" in error_type:
                    user_friendly_error = "Ошибка доступа к файлу. Пожалуйста, попробуйте еще раз."
                elif "decompression bomb" in error_msg.lower() or "exceeds limit" in error_msg.lower():
                    user_friendly_error = "Изображение слишком большое. Максимальный размер: 10000x10000 пикселей. Пожалуйста, уменьшите размер изображения."
                else:
                    user_friendly_error = "Не удалось обработать изображение. Пожалуйста, выберите другой файл."
                
                try:
                    os.remove(filepath)
                except:
                    pass
                return None, user_friendly_error
        
        # Проверяем, что размер сохраненного файла совпадает с ожидаемым (с небольшой погрешностью)
        if abs(saved_file_size - file_size) > 1024:  # Разница более 1KB
            print(f"⚠️ Предупреждение: размер файла отличается от ожидаемого ({saved_file_size} vs {file_size})")
        
        return {
            'path': web_path,
            'type': file_type,
            'size': saved_file_size,
            'filename': filename
        }, None
    except Exception as e:
        print(f"❌ Ошибка сохранения {file_type}: {str(e)}")
        # Пытаемся удалить файл, если он был создан
        try:
            if os.path.exists(filepath):
                os.remove(filepath)
        except:
            pass
        return None, f"Ошибка сохранения {file_type}: {str(e)}"

# Обратная совместимость
def save_image(image_file):
    """Устаревшая функция для обратной совместимости"""
    result, error = save_media_file(image_file)
    if result and result['type'] == 'image':
        return result['path']
    return None

def get_post_reactions(post_id):
    """Получение статистики лайков/дизлайков для поста"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    try:
        cursor.execute('''
            SELECT reaction_type, COUNT(*) as count
            FROM post_reactions
            WHERE post_id = ?
            GROUP BY reaction_type
        ''', (post_id,))
        
        results = cursor.fetchall()
        
        reactions = {'likes': 0, 'dislikes': 0}
        for reaction_type, count in results:
            if reaction_type == 'like':
                reactions['likes'] = count
            elif reaction_type == 'dislike':
                reactions['dislikes'] = count
        
        return reactions
        
    except Exception as e:
        return {'likes': 0, 'dislikes': 0}
    finally:
        conn.close()

def get_user_reaction(post_id, user_id):
    """Получение реакции пользователя на конкретный пост"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    try:
        cursor.execute('''
            SELECT reaction_type
            FROM post_reactions
            WHERE post_id = ? AND user_id = ?
        ''', (post_id, user_id))
        
        result = cursor.fetchone()
        return result[0] if result else None
        
    except Exception as e:
        return None
    finally:
        conn.close()

def set_post_reaction(post_id, user_id, reaction_type):
    """Установка/обновление реакции пользователя на пост"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    try:
        # Проверяем, существует ли пост и получаем информацию о нем
        cursor.execute('SELECT id, user_id FROM posts WHERE id = ?', (post_id,))
        post_info = cursor.fetchone()
        
        if not post_info:
            return False, "Пост не найден"
        
        post_author_id = post_info[1]
        
        # Проверяем текущую реакцию пользователя
        cursor.execute('''
            SELECT reaction_type
            FROM post_reactions
            WHERE post_id = ? AND user_id = ?
        ''', (post_id, user_id))
        
        current_reaction = cursor.fetchone()
        
        if current_reaction:
            current_reaction_type = current_reaction[0]
            
            if current_reaction_type == reaction_type:
                # Если пользователь ставит ту же реакцию - убираем её
                cursor.execute('''
                    DELETE FROM post_reactions
                    WHERE post_id = ? AND user_id = ?
                ''', (post_id, user_id))
                action = "removed"
            else:
                # Если пользователь ставит другую реакцию - меняем её
                cursor.execute('''
                    UPDATE post_reactions
                    SET reaction_type = ?, created_at = CURRENT_TIMESTAMP
                    WHERE post_id = ? AND user_id = ?
                ''', (reaction_type, post_id, user_id))
                action = "changed"
        else:
            # Если реакции не было - добавляем новую
            cursor.execute('''
                INSERT INTO post_reactions (post_id, user_id, reaction_type)
                VALUES (?, ?, ?)
            ''', (post_id, user_id, reaction_type))
            action = "added"
            
            # Отправляем уведомление автору поста о новом лайке, только если:
            # 1. Это лайк (не дизлайк)
            # 2. Лайк не от самого автора поста
            # 3. Это новая реакция (не изменение существующей)
            if reaction_type == 'like' and user_id != post_author_id and action == "added":
                # Получаем информацию о пользователе, поставившем лайк
                cursor.execute('SELECT username FROM users WHERE id = ?', (user_id,))
                liker_info = cursor.fetchone()
                
                if liker_info:
                    liker_username = liker_info[0]
                    
                    # Создаем содержимое уведомления
                    notification_content = json.dumps({
                        'post_id': post_id,
                        'text': f"@{liker_username} поставил лайк вашему посту"
                    })
                    
                    # Создаем уведомление
                    create_notification(
                        post_author_id,
                        'new_like',
                        notification_content,
                        f"/posts/{post_id}",
                        user_id,
                        conn
                    )
        
        conn.commit()
        return True, action
        
    except Exception as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()

def remove_post_reaction(post_id, user_id):
    """Удаление реакции пользователя с поста"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    try:
        cursor.execute('''
            DELETE FROM post_reactions
            WHERE post_id = ? AND user_id = ?
        ''', (post_id, user_id))
        
        rows_affected = cursor.rowcount
        conn.commit()
        return rows_affected > 0
        
    except Exception as e:
        conn.rollback()
        return False
    finally:
        conn.close()

@app.errorhandler(413)
def too_large(e):
    print(f"413 error handler triggered: {e}")
    return jsonify({
        'success': False,
        'error': 'Файл слишком большой. Максимальный размер: 50MB для изображений, 200MB для видео.'
    }), 413

# API для работы с комментариями
@app.route('/api/posts/<post_id>/comments', methods=['GET'])
def get_comments(post_id):
    """Получение комментариев к посту (ОПТИМИЗИРОВАНО)"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # Получаем комментарии с информацией об авторах
        cursor.execute('''
            SELECT c.id, c.text, c.created_at, c.user_id,
                   u.avatar_type, u.avatar_value, u.first_name, u.last_name, u.is_admin, u.is_verified
            FROM comments c
            JOIN users u ON c.user_id = u.id
            WHERE c.post_id = ?
            ORDER BY c.created_at ASC
        ''', (post_id,))
        
        results = cursor.fetchall()
        
        # Получаем информацию о текущем пользователе
        current_user_id = None
        session_token = request.cookies.get('session_token')
        if session_token:
            user = get_user_by_session(session_token)
            if user:
                current_user_id = user['id']
        
        # ОПТИМИЗАЦИЯ: Получаем все реакции одним запросом вместо N+1
        comment_ids = [row[0] for row in results]
        reactions_dict = {}
        user_reactions_dict = {}
        
        if comment_ids:
            # Получаем все реакции для всех комментариев одним запросом
            placeholders = ','.join(['?'] * len(comment_ids))
            cursor.execute(f'''
                SELECT comment_id, reaction_type, COUNT(*) as count
                FROM comment_reactions
                WHERE comment_id IN ({placeholders})
                GROUP BY comment_id, reaction_type
            ''', comment_ids)
            
            reactions_results = cursor.fetchall()
            for comment_id, reaction_type, count in reactions_results:
                if comment_id not in reactions_dict:
                    reactions_dict[comment_id] = {'likes': 0, 'dislikes': 0}
                if reaction_type == 'like':
                    reactions_dict[comment_id]['likes'] = count
                elif reaction_type == 'dislike':
                    reactions_dict[comment_id]['dislikes'] = count
            
            # Получаем реакции пользователя одним запросом
            if current_user_id:
                cursor.execute(f'''
                    SELECT comment_id, reaction_type
                    FROM comment_reactions
                    WHERE comment_id IN ({placeholders}) AND user_id = ?
                ''', comment_ids + [current_user_id])
                
                user_reactions_results = cursor.fetchall()
                for comment_id, reaction_type in user_reactions_results:
                    user_reactions_dict[comment_id] = reaction_type
        
        comments = []
        for row in results:
            comment_id = row[0]
            
            # Формируем имя автора из first_name и last_name
            author_name = f"{row[6]} {row[7]}" if row[7] else row[6]
            
            # Получаем реакции из словаря вместо отдельных запросов
            reactions = reactions_dict.get(comment_id, {'likes': 0, 'dislikes': 0})
            user_reaction = user_reactions_dict.get(comment_id) if current_user_id else None
            
            comments.append({
                'id': comment_id,
                'text': row[1],
                'created_at': row[2],
                'user_id': row[3],
                'author': author_name,
                'avatar_type': row[4],
                'avatar_value': row[5],
                'is_admin': bool(row[8]),
                'is_verified': bool(row[9]),
                'is_owner': current_user_id == row[3] if current_user_id else False,
                'reactions': reactions,
                'user_reaction': user_reaction
            })
        
        conn.close()
        
        return jsonify({
            'success': True,
            'comments': comments
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/posts/<post_id>/comments', methods=['POST'])
def create_comment(post_id):
    """Создание нового комментария"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация для создания комментариев'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        data = request.get_json()
        text = data.get('text', '').strip()
        
        if not text:
            return jsonify({
                'success': False,
                'error': 'Текст комментария не может быть пустым'
            }), 400
        
        if len(text) > 500:
            return jsonify({
                'success': False,
                'error': 'Комментарий не может быть длиннее 500 символов'
            }), 400
        
        # Проверяем, существует ли пост
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем информацию о посте и его авторе
        cursor.execute('''
            SELECT p.id, p.user_id 
            FROM posts p
            WHERE p.id = ?
        ''', (post_id,))
        post_info = cursor.fetchone()
        
        if not post_info:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Пост не найден'
            }), 404
        
        post_author_id = post_info[1]
        
        # Создаем комментарий
        current_time = get_utc_time()
        
        # Формируем имя автора
        author_name = f"{user['first_name']} {user['last_name']}" if user['last_name'] else user['first_name']
        
        cursor.execute('''
            INSERT INTO comments (post_id, user_id, text, created_at, author_name)
            VALUES (?, ?, ?, ?, ?)
        ''', (post_id, user['id'], text, current_time, author_name))
        
        comment_id = cursor.lastrowid
        conn.commit()
        
        # Создаем уведомление для автора поста, если комментарий не от него самого
        if post_author_id != user['id']:
            # Получаем информацию о авторе поста
            cursor.execute('SELECT username FROM users WHERE id = ?', (post_author_id,))
            post_author = cursor.fetchone()
            
            if post_author:
                notification_content = json.dumps({
                    'post_id': post_id,
                    'comment_id': comment_id,
                    'text': f"@{user['username']} оставил комментарий к вашему посту",
                    'comment_text': text[:50] + ('...' if len(text) > 50 else '')
                })
                
                create_notification(
                    post_author_id,
                    'new_comment',
                    notification_content,
                    f"/posts/{post_id}",
                    user['id'],
                    conn
                )
        
        conn.close()
        
        # Подготавливаем данные комментария для WebSocket
        comment_data = {
            'id': comment_id,
            'text': text,
            'created_at': current_time,
            'user_id': user['id'],
            'author': author_name,
            'avatar_type': user['avatar_type'],
            'avatar_value': user['avatar_value'],
            'is_admin': user.get('is_admin', False),
            'is_verified': user.get('is_verified', False),
            'is_owner': True,
            'reactions': {'likes': 0, 'dislikes': 0},
            'user_reaction': None
        }
        
        # WebSocket больше не используется для добавления комментариев в DOM
        # Комментарии добавляются только через API ответ
        
        return jsonify({
            'success': True,
            'message': 'Комментарий успешно добавлен',
            'comment': comment_data
        }), 201
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/comments/<int:comment_id>', methods=['DELETE'])
def delete_comment(comment_id):
    """Удаление комментария"""
    # Проверка авторизации
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({
            'success': False,
            'error': 'Необходима авторизация для удаления комментариев'
        }), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({
            'success': False,
            'error': 'Сессия недействительна'
        }), 401
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверяем, существует ли комментарий и принадлежит ли он текущему пользователю
        cursor.execute('SELECT user_id FROM comments WHERE id = ?', (comment_id,))
        comment_data = cursor.fetchone()
        
        if not comment_data:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Комментарий не найден'
            }), 404
        
        if comment_data[0] != user['id']:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Вы можете удалять только свои комментарии'
            }), 403
        
        # Удаляем комментарий
        cursor.execute('DELETE FROM comments WHERE id = ? AND user_id = ?', (comment_id, user['id']))
        
        if cursor.rowcount == 0:
            conn.close()
            return jsonify({
                'success': False,
                'error': 'Не удалось удалить комментарий'
            }), 500
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Комментарий успешно удален'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

# API для реакций на комментарии
@app.route('/api/comments/<int:comment_id>/like', methods=['POST'])
def like_comment(comment_id):
    """Лайк комментария"""
    try:
        session_token = request.cookies.get('session_token')
        if not session_token:
            return jsonify({'success': False, 'error': 'Необходимо войти в аккаунт'})
        user = get_user_by_session(session_token)
        if not user:
            return jsonify({'success': False, 'error': 'Неверная сессия'})
        user_id = user['id']
        # Проверяем, существует ли комментарий
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        cursor.execute('SELECT id, user_id, post_id FROM comments WHERE id = ?', (comment_id,))
        comment_row = cursor.fetchone()
        if not comment_row:
            conn.close()
            return jsonify({'success': False, 'error': 'Комментарий не найден'})
        comment_author_id = comment_row[1]
        post_id = comment_row[2]
        # Устанавливаем реакцию
        set_comment_reaction(comment_id, user_id, 'like')
        # Создаем уведомление для автора комментария, если лайкает не он сам
        if comment_author_id != user_id:
            notification_content = json.dumps({
                'comment_id': comment_id,
                'post_id': post_id,
                'text': f"@{user['username']} оценил ваш комментарий"
            })
            create_notification(
                comment_author_id,
                'comment_like',
                notification_content,
                f"/posts/{post_id}",
                user_id,
                conn
            )
        conn.close()
        return jsonify({'success': True, 'message': 'Лайк добавлен', 'reactions': get_comment_reactions(comment_id), 'user_reaction': 'like'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/comments/<int:comment_id>/dislike', methods=['POST'])
def dislike_comment(comment_id):
    """Дизлайк комментария"""
    try:
        session_token = request.cookies.get('session_token')
        if not session_token:
            return jsonify({'success': False, 'error': 'Необходимо войти в аккаунт'})
        user = get_user_by_session(session_token)
        if not user:
            return jsonify({'success': False, 'error': 'Неверная сессия'})
        user_id = user['id']
        # Проверяем, существует ли комментарий
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        cursor.execute('SELECT id, user_id, post_id FROM comments WHERE id = ?', (comment_id,))
        comment_row = cursor.fetchone()
        if not comment_row:
            conn.close()
            return jsonify({'success': False, 'error': 'Комментарий не найден'})
        comment_author_id = comment_row[1]
        post_id = comment_row[2]
        # Устанавливаем реакцию
        set_comment_reaction(comment_id, user_id, 'dislike')
        # Создаем уведомление для автора комментария, если дизлайкает не он сам
        if comment_author_id != user_id:
            notification_content = json.dumps({
                'comment_id': comment_id,
                'post_id': post_id,
                'text': f"@{user['username']} дизлайкнул ваш комментарий"
            })
            create_notification(
                comment_author_id,
                'comment_dislike',
                notification_content,
                f"/posts/{post_id}",
                user_id,
                conn
            )
        conn.close()
        return jsonify({'success': True, 'message': 'Дизлайк добавлен', 'reactions': get_comment_reactions(comment_id), 'user_reaction': 'dislike'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

def get_comment_reactions(comment_id):
    """Получение статистики реакций для комментария"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT reaction_type, COUNT(*) as count
        FROM comment_reactions
        WHERE comment_id = ?
        GROUP BY reaction_type
    ''', (comment_id,))
    
    reactions = {'likes': 0, 'dislikes': 0}
    
    for row in cursor.fetchall():
        reaction_type, count = row
        reactions[reaction_type + 's'] = count
    
    conn.close()
    return reactions

def get_user_comment_reaction(comment_id, user_id):
    """Получение реакции пользователя на комментарий"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT reaction_type 
        FROM comment_reactions 
        WHERE comment_id = ? AND user_id = ?
    ''', (comment_id, user_id))
    
    result = cursor.fetchone()
    conn.close()
    
    return result[0] if result else None

def set_comment_reaction(comment_id, user_id, reaction_type):
    """Установка реакции пользователя на комментарий"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    try:
        # Получаем информацию о комментарии и его авторе
        cursor.execute('''
            SELECT c.id, c.user_id, c.post_id, u.username 
            FROM comments c
            JOIN users u ON c.user_id = u.id
            WHERE c.id = ?
        ''', (comment_id,))
        
        comment_info = cursor.fetchone()
        if not comment_info:
            conn.close()
            return
        
        comment_author_id = comment_info[1]
        post_id = comment_info[2]
        
        # Проверяем текущую реакцию пользователя
        cursor.execute('''
            SELECT reaction_type FROM comment_reactions 
            WHERE comment_id = ? AND user_id = ?
        ''', (comment_id, user_id))
        
        current_reaction = cursor.fetchone()
        action = None
        
        if current_reaction:
            current_reaction_type = current_reaction[0]
            
            if current_reaction_type == reaction_type:
                # Убираем реакцию, если пользователь нажал на ту же кнопку
                cursor.execute('''
                    DELETE FROM comment_reactions 
                    WHERE comment_id = ? AND user_id = ?
                ''', (comment_id, user_id))
                action = "removed"
            else:
                # Меняем реакцию
                cursor.execute('''
                    UPDATE comment_reactions 
                    SET reaction_type = ? 
                    WHERE comment_id = ? AND user_id = ?
                ''', (reaction_type, comment_id, user_id))
                action = "changed"
        else:
            # Добавляем новую реакцию
            cursor.execute('''
                INSERT INTO comment_reactions (comment_id, user_id, reaction_type)
                VALUES (?, ?, ?)
            ''', (comment_id, user_id, reaction_type))
            action = "added"
        
        conn.commit()
        
        # Отправляем уведомление автору комментария о новой реакции, только если:
        # 1. Это лайк (не дизлайк)
        # 2. Реакция не от самого автора комментария
        # 3. Это новая реакция (не изменение существующей)
        if reaction_type == 'like' and user_id != comment_author_id and action == "added":
            # Получаем информацию о пользователе, поставившем лайк
            cursor.execute('SELECT username FROM users WHERE id = ?', (user_id,))
            liker_info = cursor.fetchone()
            
            if liker_info:
                liker_username = liker_info[0]
                
                # Создаем содержимое уведомления
                notification_content = json.dumps({
                    'post_id': post_id,
                    'comment_id': comment_id,
                    'text': f"@{liker_username} понравился ваш комментарий"
                })
                
                # Создаем уведомление
                create_notification(
                    comment_author_id,
                    'comment_like',
                    notification_content,
                    f"/posts/{post_id}",
                    user_id,
                    conn
                )
        
    except Exception as e:
        print(f"Ошибка при установке реакции на комментарий: {e}")
        conn.rollback()
    finally:
        conn.close()

# Функции для работы с уведомлениями
def create_notification(user_id, notification_type, content, link=None, sender_id=None, conn=None):
    """
    Создает новое уведомление для пользователя
    
    Args:
        user_id (int): ID пользователя, которому адресовано уведомление
        notification_type (str): Тип уведомления ('new_follower', 'new_comment', 'new_like', и т.д.)
        content (str): JSON строка с содержимым уведомления
        link (str, optional): Ссылка, на которую ведет уведомление
        sender_id (int, optional): ID пользователя, который вызвал уведомление
        conn (sqlite3.Connection, optional): Существующее соединение с базой данных
    
    Returns:
        bool: Успешность создания уведомления
    """
    close_connection = False
    try:
        if conn is None:
            conn = sqlite3.connect('kposts.db')
            close_connection = True
            
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO notifications (user_id, type, content, link, sender_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (user_id, notification_type, content, link, sender_id, get_utc_time()))
        
        notification_id = cursor.lastrowid
        
        if close_connection:
            conn.commit()
            conn.close()
        
        # Отправляем уведомление через WebSocket
        try:
            # Получаем информацию об уведомлении для отправки
            notification_data = {
                'id': notification_id,
                'type': notification_type,
                'content': content,
                'link': link,
                'sender_id': sender_id,
                'created_at': get_utc_time()
            }
            broadcast_notification(user_id, notification_data)
            
            # Отправляем обновление счетчика уведомлений
            cursor.execute('''
                SELECT COUNT(*) FROM notifications
                WHERE user_id = ? AND is_read = 0
            ''', (user_id,))
            unread_count = cursor.fetchone()[0]
            broadcast_notification_count_update(user_id, unread_count)
        except Exception as e:
            print(f"Ошибка отправки WebSocket уведомления: {str(e)}")
        
        return True
    except Exception as e:
        print(f"Ошибка при создании уведомления: {e}")
        if close_connection and conn:
            try:
                conn.rollback()
                conn.close()
            except:
                pass
        return False

def get_user_notifications(user_id, limit=20, offset=0, include_read=False):
    """
    Получает список уведомлений пользователя
    
    Args:
        user_id (int): ID пользователя
        limit (int, optional): Количество уведомлений для выборки
        offset (int, optional): Смещение для пагинации
        include_read (bool, optional): Включать прочитанные уведомления
    
    Returns:
        list: Список уведомлений
    """
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        where_clause = "user_id = ?"
        params = [user_id]
        
        if not include_read:
            where_clause += " AND is_read = 0"
        
        # Получаем уведомления с информацией об отправителе (если есть)
        cursor.execute(f'''
            SELECT n.id, n.type, n.content, n.is_read, n.created_at, n.link, n.sender_id, 
                   u.first_name, u.last_name, u.username, u.avatar_type, u.avatar_value, u.is_verified
            FROM notifications n
            LEFT JOIN users u ON n.sender_id = u.id
            WHERE {where_clause}
            ORDER BY n.created_at DESC
            LIMIT ? OFFSET ?
        ''', params + [limit, offset])
        
        notifications = []
        for row in cursor.fetchall():
            # Форматируем время для отображения
            time_formatted = format_time_for_display(row[4])
            
            notification = {
                'id': row[0],
                'type': row[1],
                'content': row[2],
                'is_read': bool(row[3]),
                'created_at': row[4],  # Оригинальное UTC время
                'time_formatted': time_formatted,  # Форматированное время для отображения
                'link': row[5],
                'sender_id': row[6]
            }
            
            # Добавляем информацию об отправителе, если есть
            if row[6]:  # если есть sender_id
                notification['sender'] = {
                    'first_name': row[7],
                    'last_name': row[8],
                    'username': row[9],
                    'avatar_type': row[10],
                    'avatar_value': row[11],
                    'is_verified': bool(row[12])
                }
            
            notifications.append(notification)
        
        # Получаем общее количество непрочитанных уведомлений
        cursor.execute('''
            SELECT COUNT(*) FROM notifications
            WHERE user_id = ? AND is_read = 0
        ''', (user_id,))
        
        unread_count = cursor.fetchone()[0]
        
        conn.close()
        
        return {
            'notifications': notifications,
            'unread_count': unread_count,
            'has_more': len(notifications) == limit
        }
        
    except Exception as e:
        print(f"Ошибка при получении уведомлений: {e}")
        return {
            'notifications': [],
            'unread_count': 0,
            'has_more': False
        }

def mark_notification_read(notification_id, user_id):
    """
    Отмечает уведомление как прочитанное
    
    Args:
        notification_id (int): ID уведомления
        user_id (int): ID пользователя (для проверки принадлежности)
    
    Returns:
        bool: Успешность операции
    """
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE notifications
            SET is_read = 1
            WHERE id = ? AND user_id = ?
        ''', (notification_id, user_id))
        
        success = cursor.rowcount > 0
        conn.commit()
        conn.close()
        
        # Отправляем обновление через WebSocket
        if success:
            try:
                broadcast_notification_update(user_id, notification_id, {'is_read': True})
            except Exception as e:
                print(f"Ошибка отправки WebSocket уведомления об обновлении: {str(e)}")
        
        return success
    except Exception as e:
        print(f"Ошибка при отметке уведомления как прочитанное: {e}")
        return False

def mark_all_notifications_read(user_id):
    """
    Отмечает все уведомления пользователя как прочитанные
    
    Args:
        user_id (int): ID пользователя
    
    Returns:
        int: Количество обновленных уведомлений
    """
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE notifications
            SET is_read = 1
            WHERE user_id = ? AND is_read = 0
        ''', (user_id,))
        
        updated_count = cursor.rowcount
        conn.commit()
        conn.close()
        
        return updated_count
    except Exception as e:
        print(f"Ошибка при отметке всех уведомлений как прочитанные: {e}")
        return 0

def delete_notification(notification_id, user_id):
    """
    Удаляет уведомление
    
    Args:
        notification_id (int): ID уведомления
        user_id (int): ID пользователя (для проверки принадлежности)
    
    Returns:
        bool: Успешность операции
    """
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('''
            DELETE FROM notifications
            WHERE id = ? AND user_id = ?
        ''', (notification_id, user_id))
        
        success = cursor.rowcount > 0
        conn.commit()
        conn.close()
        
        # Отправляем уведомление об удалении через WebSocket
        if success:
            try:
                broadcast_notification_deletion(user_id, notification_id)
            except Exception as e:
                print(f"Ошибка отправки WebSocket уведомления об удалении: {str(e)}")
        
        return success
    except Exception as e:
        print(f"Ошибка при удалении уведомления: {e}")
        return False

# API эндпоинты для уведомлений
@app.route('/api/notifications', methods=['GET'])
def get_notifications():
    """Получение списка уведомлений для текущего пользователя"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401

    limit = int(request.args.get('limit', 20))
    offset = int(request.args.get('offset', 0))
    include_read = request.args.get('include_read', 'false').lower() == 'true'
    
    # Ограничиваем размер выборки
    limit = min(limit, 50)
    
    result = get_user_notifications(user['id'], limit, offset, include_read)
    
    return jsonify({
        'success': True,
        'notifications': result['notifications'],
        'unread_count': result['unread_count'],
        'has_more': result['has_more']
    })

@app.route('/api/notifications/count', methods=['GET'])
def get_notification_count():
    """Получение количества непрочитанных уведомлений для текущего пользователя"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT COUNT(*) FROM notifications
            WHERE user_id = ? AND is_read = 0
        ''', (user['id'],))
        
        unread_count = cursor.fetchone()[0]
        conn.close()
        
        return jsonify({
            'success': True,
            'unread_count': unread_count
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/notifications/<int:notification_id>/read', methods=['POST'])
def mark_notification_as_read(notification_id):
    """Отметка конкретного уведомления как прочитанного"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401

    success = mark_notification_read(notification_id, user['id'])
    
    if success:
        return jsonify({
            'success': True,
            'message': 'Уведомление отмечено как прочитанное'
        })
    else:
        return jsonify({
            'success': False,
            'error': 'Уведомление не найдено или не принадлежит пользователю'
        }), 404

@app.route('/api/notifications/read-all', methods=['POST'])
def mark_all_as_read():
    """Отметка всех уведомлений пользователя как прочитанных"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401

    updated_count = mark_all_notifications_read(user['id'])
    
    return jsonify({
        'success': True,
        'message': f'Отмечено как прочитанные: {updated_count} уведомлений',
        'updated_count': updated_count
    })

@app.route('/api/notifications/<int:notification_id>', methods=['DELETE'])
def remove_notification(notification_id):
    """Удаление конкретного уведомления"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401

    success = delete_notification(notification_id, user['id'])
    
    if success:
        return jsonify({
            'success': True,
            'message': 'Уведомление удалено'
        })
    else:
        return jsonify({
            'success': False,
            'error': 'Уведомление не найдено или не принадлежит пользователю'
        }), 404

# API эндпоинты для управления деликатным контентом
@app.route('/api/admin/sensitive-posts', methods=['GET'])
def admin_get_sensitive_posts():
    """Получение списка постов с деликатным контентом для админов"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем посты с деликатным контентом
        cursor.execute('''
            SELECT p.id, p.text, p.created_at, p.is_sensitive,
                   u.username, u.first_name, u.last_name
            FROM posts p
            JOIN users u ON p.user_id = u.id
            WHERE p.is_sensitive = 1
            ORDER BY p.created_at DESC
        ''')
        
        posts = []
        for row in cursor.fetchall():
            post_id, text, created_at, is_sensitive, username, first_name, last_name = row
            
            # Форматируем время
            time_info = format_time_for_display(created_at)
            
            posts.append({
                'id': post_id,
                'text': text[:100] + '...' if len(text) > 100 else text,
                'full_text': text,
                'author_name': f"{first_name} {last_name}".strip(),
                'username': username,
                'user_full_name': f"{first_name} {last_name}".strip(),
                'created_at': created_at,
                'time_display': time_info['display'],
                'is_sensitive': bool(is_sensitive)
            })
        
        conn.close()
        
        return jsonify({
            'success': True,
            'posts': posts
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/admin/posts/search', methods=['GET'])
def admin_search_posts():
    """Поиск постов для админов по ID или тексту"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'success': False, 'error': 'Пустой поисковый запрос'}), 400

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Поиск по ID поста или тексту
        try:
            # Пытаемся найти по ID (если запрос - число)
            post_id = int(query)
            cursor.execute('''
                SELECT p.id, p.text, p.created_at, p.is_sensitive,
                       u.username, u.first_name, u.last_name
                FROM posts p
                JOIN users u ON p.user_id = u.id
                WHERE p.id = ? OR p.text LIKE ?
                ORDER BY p.created_at DESC
                LIMIT 20
            ''', (post_id, f'%{query}%'))
        except ValueError:
            # Если запрос не число, ищем только по тексту
            cursor.execute('''
                SELECT p.id, p.text, p.created_at, p.is_sensitive,
                       u.username, u.first_name, u.last_name
                FROM posts p
                JOIN users u ON p.user_id = u.id
                WHERE p.text LIKE ?
                ORDER BY p.created_at DESC
                LIMIT 20
            ''', (f'%{query}%',))
        
        posts = []
        for row in cursor.fetchall():
            post_id, text, created_at, is_sensitive, username, first_name, last_name = row
            
            # Форматируем время
            time_info = format_time_for_display(created_at)
            
            posts.append({
                'id': post_id,
                'text': text[:100] + '...' if len(text) > 100 else text,
                'full_text': text,
                'author_name': f"{first_name} {last_name}".strip(),
                'username': username,
                'user_full_name': f"{first_name} {last_name}".strip(),
                'created_at': created_at,
                'time_display': time_info['display'],
                'is_sensitive': bool(is_sensitive)
            })
        
        conn.close()
        
        return jsonify({
            'success': True,
            'posts': posts
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/admin/posts/<post_id>/toggle-sensitive', methods=['POST'])
def admin_toggle_sensitive_post(post_id):
    """Переключение метки деликатного контента для поста"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401

    user = get_user_by_session(session_token)
    if not user or not is_admin_user(user):
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем текущее состояние
        cursor.execute('SELECT is_sensitive FROM posts WHERE id = ?', (post_id,))
        result = cursor.fetchone()
        
        if not result:
            conn.close()
            return jsonify({'success': False, 'error': 'Пост не найден'}), 404
        
        current_sensitive = bool(result[0])
        new_sensitive = not current_sensitive
        
        # Обновляем метку
        cursor.execute('UPDATE posts SET is_sensitive = ? WHERE id = ?', (new_sensitive, post_id))
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': f'Метка деликатного контента {"установлена" if new_sensitive else "удалена"}',
            'is_sensitive': new_sensitive
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'Ошибка сервера: {str(e)}'
        }), 500

@app.route('/api/time')
def get_server_time():
    """Возвращает текущее UTC время в ISO-формате"""
    now = datetime.utcnow()
    return jsonify({
        'utc': now.strftime('%Y-%m-%dT%H:%M:%SZ'),
        'timestamp': int(now.timestamp())
    })

# API эндпоинты для мессенджера

@app.route('/api/chats', methods=['GET'])
def get_user_chats():
    """Получение списка чатов пользователя"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем чаты пользователя с последними сообщениями
        cursor.execute('''
            SELECT 
                c.id,
                CASE 
                    WHEN c.user1_id = ? THEN c.user2_id
                    ELSE c.user1_id
                END as other_user_id,
                u.first_name,
                u.last_name,
                u.username,
                u.avatar_type,
                u.avatar_value,
                u.is_verified,
                COALESCE(c.last_message_at, c.created_at) as last_message_at,
                (SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id AND m.is_read = 0 AND m.sender_id != ?) as unread_count,
                (SELECT m.text FROM messages m WHERE m.chat_id = c.id ORDER BY m.created_at DESC LIMIT 1) as last_message
            FROM chats c
            JOIN users u ON (c.user1_id = u.id OR c.user2_id = u.id) AND u.id != ?
            WHERE c.user1_id = ? OR c.user2_id = ?
            ORDER BY COALESCE(c.last_message_at, c.created_at) DESC
        ''', (user['id'], user['id'], user['id'], user['id'], user['id']))
        
        chats_data = cursor.fetchall()
        conn.close()
        
        chats = []
        for chat_data in chats_data:
            chats.append({
                'id': chat_data[0],
                'other_user': {
                    'id': chat_data[1],
                    'first_name': chat_data[2],
                    'last_name': chat_data[3],
                    'username': chat_data[4],
                    'avatar_type': chat_data[5],
                    'avatar_value': chat_data[6],
                    'is_verified': bool(chat_data[7]),
                    'full_name': f"{chat_data[2]} {chat_data[3]}".strip()
                },
                'last_message_at': chat_data[8],
                'unread_count': chat_data[9],
                'last_message': chat_data[10] or ''
            })
        
        return jsonify({
            'success': True,
            'chats': chats
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/chats/<int:other_user_id>/messages', methods=['GET'])
def get_chat_messages(other_user_id):
    """Получение сообщений чата с пользователем"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Создаем таблицу deleted_messages если она не существует (временное решение)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS deleted_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                deleted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(message_id, user_id)
            )
        ''')
        
        # Получаем или создаем чат
        chat_id = get_or_create_chat(user['id'], other_user_id)
        
        if not chat_id:
            return jsonify({'success': False, 'error': 'Ошибка создания чата'}), 500
        
        # Получаем сообщения (исключаем удаленные для текущего пользователя)
        cursor.execute('''
            SELECT 
                m.id,
                m.sender_id,
                m.text,
                m.media_url,
                m.media_type,
                m.is_read,
                m.created_at,
                u.first_name,
                u.last_name,
                u.username,
                u.avatar_type,
                u.avatar_value
            FROM messages m
            JOIN users u ON m.sender_id = u.id
            LEFT JOIN deleted_messages dm ON m.id = dm.message_id AND dm.user_id = ?
            WHERE m.chat_id = ? AND dm.message_id IS NULL
            ORDER BY m.created_at ASC
        ''', (user['id'], chat_id))
        
        messages_data = cursor.fetchall()
        
        # Отмечаем сообщения как прочитанные
        cursor.execute('''
            UPDATE messages 
            SET is_read = 1 
            WHERE chat_id = ? AND sender_id != ? AND is_read = 0
        ''', (chat_id, user['id']))
        
        # Проверяем, были ли обновлены сообщения
        updated_count = cursor.rowcount
        
        conn.commit()
        conn.close()
        
        # Отправляем уведомление о прочтении сообщений
        if updated_count > 0:
            broadcast_messages_read(chat_id, user['id'])
        
        messages = []
        for msg_data in messages_data:
            messages.append({
                'id': msg_data[0],
                'sender_id': msg_data[1],
                'text': msg_data[2],
                'media_url': msg_data[3],
                'media_type': msg_data[4],
                'is_read': bool(msg_data[5]),
                'created_at': msg_data[6],
                'sender': {
                    'first_name': msg_data[7],
                    'last_name': msg_data[8],
                    'username': msg_data[9],
                    'avatar_type': msg_data[10],
                    'avatar_value': msg_data[11],
                    'full_name': f"{msg_data[7]} {msg_data[8]}".strip()
                },
                'is_own': msg_data[1] == user['id']
            })
        
        return jsonify({
            'success': True,
            'chat_id': chat_id,
            'messages': messages
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/users/search', methods=['GET'])
def search_users():
    """Поиск пользователей по имени и username"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'success': False, 'error': 'Пустой поисковый запрос'}), 400
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Поиск по имени, фамилии и username (исключая email)
        cursor.execute('''
            SELECT 
                id, first_name, last_name, username, 
                avatar_type, avatar_value, is_verified
            FROM users 
            WHERE (LOWER(first_name) LIKE LOWER(?) OR LOWER(last_name) LIKE LOWER(?) OR LOWER(username) LIKE LOWER(?))
            AND id != ?
            ORDER BY 
                CASE 
                    WHEN LOWER(username) LIKE LOWER(?) THEN 1
                    WHEN LOWER(first_name) LIKE LOWER(?) OR LOWER(last_name) LIKE LOWER(?) THEN 2
                    ELSE 3
                END,
                username
            LIMIT 20
        ''', (f'%{query}%', f'%{query}%', f'%{query}%', user['id'], 
              f'{query}%', f'{query}%', f'{query}%'))
        
        users_data = cursor.fetchall()
        conn.close()
        
        users = []
        for user_data in users_data:
            users.append({
                'id': user_data[0],
                'first_name': user_data[1],
                'last_name': user_data[2],
                'username': user_data[3],
                'avatar_type': user_data[4],
                'avatar_value': user_data[5],
                'is_verified': bool(user_data[6]),
                'full_name': f"{user_data[1]} {user_data[2]}".strip()
            })
        
        return jsonify({
            'success': True,
            'users': users
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/chats/<int:other_user_id>/messages/read', methods=['POST'])
def mark_chat_messages_read(other_user_id):
    """Отметка сообщений чата как прочитанных"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем чат
        chat_id = get_or_create_chat(user['id'], other_user_id)
        
        if not chat_id:
            return jsonify({'success': False, 'error': 'Чат не найден'}), 404
        
        # Отмечаем сообщения как прочитанные
        cursor.execute('''
            UPDATE messages 
            SET is_read = 1 
            WHERE chat_id = ? AND sender_id != ? AND is_read = 0
        ''', (chat_id, user['id']))
        
        updated_count = cursor.rowcount
        conn.commit()
        conn.close()
        
        # Отправляем уведомление о прочтении сообщений
        if updated_count > 0:
            broadcast_messages_read(chat_id, user['id'])
        
        return jsonify({
            'success': True,
            'updated_count': updated_count
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/chats/<int:other_user_id>/create', methods=['POST'])
def create_chat(other_user_id):
    """Создать чат с пользователем"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    # Проверяем, что пользователь не пытается создать чат с самим собой
    if user['id'] == other_user_id:
        return jsonify({'success': False, 'error': 'Нельзя создать чат с самим собой'}), 400
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Проверяем, что целевой пользователь существует
        cursor.execute('SELECT id FROM users WHERE id = ?', (other_user_id,))
        other_user = cursor.fetchone()
        
        if not other_user:
            conn.close()
            return jsonify({'success': False, 'error': 'Пользователь не найден'}), 404
        
        # Создаем или получаем существующий чат
        chat_id = get_or_create_chat(user['id'], other_user_id)
        
        if not chat_id:
            conn.close()
            return jsonify({'success': False, 'error': 'Ошибка создания чата'}), 500
        
        conn.close()
        return jsonify({'success': True, 'chat_id': chat_id})
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/chats/<int:other_user_id>/delete', methods=['DELETE'])
def delete_chat(other_user_id):
    """Удалить чат с пользователем"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    try:
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Находим чат между пользователями
        cursor.execute('''
            SELECT id FROM chats 
            WHERE (user1_id = ? AND user2_id = ?) OR (user1_id = ? AND user2_id = ?)
        ''', (user['id'], other_user_id, other_user_id, user['id']))
        
        chat = cursor.fetchone()
        
        if not chat:
            conn.close()
            return jsonify({'success': False, 'error': 'Чат не найден'}), 404
        
        chat_id = chat[0]
        
        # Удаляем все сообщения в чате
        cursor.execute('DELETE FROM messages WHERE chat_id = ?', (chat_id,))
        
        # Удаляем сам чат
        cursor.execute('DELETE FROM chats WHERE id = ?', (chat_id,))
        
        conn.commit()
        conn.close()
        
        return jsonify({'success': True})
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/upload-media', methods=['POST'])
def upload_media():
    """Загрузка медиа-файлов для чата"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    if 'file' not in request.files:
        return jsonify({'success': False, 'error': 'Файл не найден'}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'error': 'Файл не выбран'}), 400
    
    if not allowed_file(file.filename):
        return jsonify({'success': False, 'error': 'Неподдерживаемый тип файла'}), 400
    
    # Проверяем размер файла
    file.seek(0, 2)  # Перемещаемся в конец файла
    file_size = file.tell()
    file.seek(0)  # Возвращаемся в начало
    
    if is_image_file(file.filename) and file_size > MAX_IMAGE_SIZE:
        return jsonify({'success': False, 'error': f'Размер изображения превышает {MAX_IMAGE_SIZE // (1024*1024)}MB'}), 400
    
    if is_video_file(file.filename) and file_size > MAX_VIDEO_SIZE:
        return jsonify({'success': False, 'error': f'Размер видео превышает {MAX_VIDEO_SIZE // (1024*1024)}MB'}), 400
    
    try:
        # Сохраняем файл
        result, error = save_media_file(file)
        
        if error:
            return jsonify({'success': False, 'error': error}), 400
        
        if not result:
            return jsonify({'success': False, 'error': 'Ошибка сохранения файла'}), 500
        
        # Возвращаем результат
        response_data = {
            'success': True,
            'file_url': result['path'],
            'filename': result['filename'],
            'type': result['type'],
            'size': result['size']
        }
        
        print(f"📤 Отправляем ответ клиенту: {response_data}")
        
        return jsonify(response_data)
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сохранения файла: {str(e)}'}), 500

@app.route('/api/chats/<int:other_user_id>/messages', methods=['POST'])
def send_message(other_user_id):
    """Отправка сообщения"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    try:
        data = request.get_json()
        text = data.get('text', '').strip()
        media_url = data.get('media_url', '')
        media_type = data.get('media_type', '')
        
        if not text and not media_url:
            return jsonify({'success': False, 'error': 'Сообщение не может быть пустым'}), 400
        
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Получаем или создаем чат
        chat_id = get_or_create_chat(user['id'], other_user_id)
        
        if not chat_id:
            return jsonify({'success': False, 'error': 'Ошибка создания чата'}), 500
        
        # Добавляем сообщение
        cursor.execute('''
            INSERT INTO messages (chat_id, sender_id, text, media_url, media_type)
            VALUES (?, ?, ?, ?, ?)
        ''', (chat_id, user['id'], text, media_url, media_type))
        
        message_id = cursor.lastrowid
        
        # Обновляем время последнего сообщения в чате
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute('''
            UPDATE chats 
            SET last_message_at = ? 
            WHERE id = ?
        ''', (current_time, chat_id))
        
        conn.commit()
        conn.close()
        
        # Формируем данные сообщения для WebSocket
        message_data = {
            'id': message_id,
            'chat_id': chat_id,
            'sender_id': user['id'],
            'text': text,
            'media_url': media_url,
            'media_type': media_type,
            'created_at': current_time,
            'is_read': False,  # Новые сообщения не прочитаны
            'sender': {
                'first_name': user['first_name'],
                'last_name': user['last_name'],
                'username': user['username'],
                'avatar_type': user['avatar_type'],
                'avatar_value': user['avatar_value'],
                'full_name': f"{user['first_name']} {user['last_name']}".strip()
            },
            'is_own': True
        }
        
        # Отправляем через WebSocket
        broadcast_new_message(chat_id, message_data)
        
        return jsonify({
            'success': True,
            'message': message_data
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

@app.route('/api/messages/<int:message_id>/delete', methods=['DELETE'])
def delete_message(message_id):
    """Удаление сообщения"""
    session_token = request.cookies.get('session_token')
    if not session_token:
        return jsonify({'success': False, 'error': 'Необходима авторизация'}), 401
    
    user = get_user_by_session(session_token)
    if not user:
        return jsonify({'success': False, 'error': 'Сессия недействительна'}), 401
    
    try:
        data = request.get_json()
        delete_type = data.get('delete_type', 'for_me')  # 'for_me' или 'for_all'
        
        conn = sqlite3.connect('kposts.db')
        cursor = conn.cursor()
        
        # Создаем таблицу deleted_messages если она не существует (временное решение)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS deleted_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                deleted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(message_id, user_id)
            )
        ''')
        
        # Получаем информацию о сообщении
        cursor.execute('''
            SELECT m.id, m.sender_id, m.chat_id, m.text, m.media_url, m.media_type, m.created_at
            FROM messages m
            WHERE m.id = ?
        ''', (message_id,))
        
        message = cursor.fetchone()
        if not message:
            conn.close()
            return jsonify({'success': False, 'error': 'Сообщение не найдено'}), 404
        
        sender_id, chat_id = message[1], message[2]
        
        # Проверяем права на удаление
        if sender_id != user['id']:
            # Если это не наше сообщение, можем удалить только для себя
            if delete_type == 'for_all':
                conn.close()
                return jsonify({'success': False, 'error': 'Нельзя удалить чужое сообщение для всех'}), 403
            delete_type = 'for_me'
        
        if delete_type == 'for_all':
            # Удаляем сообщение полностью из базы данных
            cursor.execute('DELETE FROM messages WHERE id = ?', (message_id,))
            
            # Отправляем уведомление через WebSocket
            socketio.emit('message_deleted', {
                'message_id': message_id,
                'chat_id': chat_id,
                'delete_type': 'for_all'
            }, room=f'chat_{chat_id}')
            
        else:
            # Удаляем только для текущего пользователя (добавляем в таблицу удаленных)
            cursor.execute('''
                INSERT OR REPLACE INTO deleted_messages (message_id, user_id)
                VALUES (?, ?)
            ''', (message_id, user['id']))
            
            # НЕ отправляем WebSocket событие для "for_me" - 
            # сообщение будет скрыто при следующей загрузке чата
        
        conn.commit()
        conn.close()
        
        return jsonify({'success': True, 'delete_type': delete_type})
        
    except Exception as e:
        return jsonify({'success': False, 'error': f'Ошибка сервера: {str(e)}'}), 500

 # WebSocket обработчики
@socketio.on('connect')
def handle_connect():
    """Обработчик подключения клиента"""
    print(f'Клиент подключился: {request.sid}')
    emit('connected', {'message': 'Подключение установлено'})

@socketio.on('join_posts_room')
def handle_join_posts_room(data):
    """Присоединение к комнате постов"""
    join_room('posts')
    emit('joined_posts_room', {'message': 'Присоединились к ленте постов'})

@socketio.on('leave_posts_room')
def handle_leave_posts_room():
    """Покидание комнаты постов"""
    leave_room('posts')
    emit('left_posts_room', {'message': 'Покинули ленту постов'})

@socketio.on('join_notifications_room')
def handle_join_notifications_room(data):
    """Присоединение к комнате уведомлений"""
    user_id = data.get('user_id')
    if user_id:
        join_room(f'notifications_{user_id}')
        emit('joined_notifications_room', {'message': 'Присоединились к уведомлениям'})

@socketio.on('leave_notifications_room')
def handle_leave_notifications_room(data):
    """Покидание комнаты уведомлений"""
    user_id = data.get('user_id')
    if user_id:
        leave_room(f'notifications_{user_id}')
        emit('left_notifications_room', {'message': 'Покинули уведомления'})

# Глобальная переменная для хранения онлайн пользователей
online_users = {}

@socketio.on('join_online_room')
def handle_join_online_room():
    """Присоединение к комнате онлайн пользователей"""
    session_token = request.cookies.get('session_token')
    
    if session_token:
        user = get_user_by_session(session_token)
        if user:
            user_id = user['id']
            # Проверяем, есть ли уже этот пользователь в списке
            existing_sid = None
            for sid, existing_user in online_users.items():
                if existing_user['id'] == user_id:
                    existing_sid = sid
                    break
            
            # Если пользователь уже есть, удаляем старое подключение
            if existing_sid:
                del online_users[existing_sid]
            
            online_users[request.sid] = {
                'id': user_id,
                'first_name': user['first_name'],
                'last_name': user['last_name'],
                'avatar_type': user['avatar_type'],
                'avatar_value': user['avatar_value']
            }
        else:
            # Неавторизованный пользователь
            online_users[request.sid] = {
                'id': f'guest_{request.sid}',
                'first_name': 'Гость',
                'last_name': '',
                'avatar_type': 'color',
                'avatar_value': 'linear-gradient(135deg, #a1c4fd 0%, #c2e9fb 100%)'
            }
    else:
        # Неавторизованный пользователь
        online_users[request.sid] = {
            'id': f'guest_{request.sid}',
            'first_name': 'Гость',
            'last_name': '',
            'avatar_type': 'color',
            'avatar_value': 'linear-gradient(135deg, #a1c4fd 0%, #c2e9fb 100%)'
        }
    
    join_room('online_users')
    
    # Отправляем обновленный список всем клиентам
    broadcast_online_users_update()
    
    emit('joined_online_room', {'message': 'Присоединились к отслеживанию онлайн пользователей'})

@socketio.on('disconnect')
def handle_disconnect():
    """Обработчик отключения клиента"""
    print(f'Клиент отключился: {request.sid}')
    
    # Удаляем пользователя из списка онлайн
    if request.sid in online_users:
        del online_users[request.sid]
        
        # Отправляем обновленный список всем клиентам
        broadcast_online_users_update()

def broadcast_online_users_update():
    """Отправка обновленного списка онлайн пользователей"""
    # Убираем дубликаты пользователей, оставляя только уникальных
    unique_users = {}
    for sid, user in online_users.items():
        user_id = user['id']
        if user_id not in unique_users:
            unique_users[user_id] = user
    
    users_list = list(unique_users.values())
    socketio.emit('online_users_update', {
        'users': users_list
    }, room='online_users')

def broadcast_new_post(post_data):
    """Отправка нового поста всем клиентам в комнате постов"""
    socketio.emit('new_post', post_data, room='posts')

def broadcast_post_update(post_id, update_data):
    """Отправка обновления поста всем клиентам"""
    socketio.emit('post_updated', {
        'post_id': post_id,
        'update': update_data
    }, room='posts')

def broadcast_post_deletion(post_id):
    """Отправка уведомления об удалении поста"""
    socketio.emit('post_deleted', {
        'post_id': post_id
    }, room='posts')

def broadcast_reaction_update(post_id, reactions, user_reaction):
    """Отправка обновления реакций на пост"""
    socketio.emit('reaction_updated', {
        'post_id': post_id,
        'reactions': reactions,
        'user_reaction': user_reaction
    }, room='posts')

def broadcast_comment_update(post_id, comment_data):
    """Отправка нового комментария"""
    socketio.emit('new_comment', {
        'post_id': post_id,
        'comment': comment_data
    }, room='posts')

def broadcast_notification(user_id, notification_data):
    """Отправка нового уведомления конкретному пользователю"""
    socketio.emit('new_notification', notification_data, room=f'notifications_{user_id}')

def broadcast_notification_update(user_id, notification_id, update_data):
    """Отправка обновления уведомления"""
    socketio.emit('notification_updated', {
        'notification_id': notification_id,
        'update': update_data
    }, room=f'notifications_{user_id}')

def broadcast_notification_deletion(user_id, notification_id):
    """Отправка уведомления об удалении уведомления"""
    socketio.emit('notification_deleted', {
        'notification_id': notification_id
    }, room=f'notifications_{user_id}')

def broadcast_notification_count_update(user_id, unread_count):
    """Отправка обновления счетчика уведомлений"""
    socketio.emit('notification_count_updated', {
        'unread_count': unread_count
    }, room=f'notifications_{user_id}')

def broadcast_followers_count_update(user_id, followers_count, following_count):
    """Отправка обновления количества подписчиков через WebSocket"""
    try:
        socketio.emit('followers_count_update', {
            'user_id': user_id,
            'followers_count': followers_count,
            'following_count': following_count
        }, room=f'profile_{user_id}')
    except Exception as e:
        print(f"Ошибка отправки WebSocket уведомления о количестве подписчиков: {str(e)}")

def get_or_create_chat(user1_id, user2_id):
    """Получение или создание чата между двумя пользователями"""
    conn = sqlite3.connect('kposts.db')
    cursor = conn.cursor()
    
    try:
        # Ищем существующий чат (в любом порядке пользователей)
        cursor.execute('''
            SELECT id FROM chats 
            WHERE (user1_id = ? AND user2_id = ?) OR (user1_id = ? AND user2_id = ?)
        ''', (user1_id, user2_id, user2_id, user1_id))
        
        chat = cursor.fetchone()
        
        if chat:
            chat_id = chat[0]
        else:
            # Создаем новый чат
            try:
                cursor.execute('''
                    INSERT INTO chats (user1_id, user2_id) 
                    VALUES (?, ?)
                ''', (user1_id, user2_id))
                chat_id = cursor.lastrowid
            except sqlite3.IntegrityError:
                # Если произошла ошибка UNIQUE, значит чат уже существует
                # Повторно ищем чат
                cursor.execute('''
                    SELECT id FROM chats 
                    WHERE (user1_id = ? AND user2_id = ?) OR (user1_id = ? AND user2_id = ?)
                ''', (user1_id, user2_id, user2_id, user1_id))
                chat = cursor.fetchone()
                chat_id = chat[0] if chat else None
        
        conn.commit()
        conn.close()
        return chat_id
    except Exception as e:
        print(f"Ошибка в get_or_create_chat: {e}")
        conn.close()
        return None

def broadcast_new_message(chat_id, message_data):
    """Отправка нового сообщения через WebSocket"""
    try:
        # Отправляем сообщение всем участникам чата
        # Каждый клиент сам определит is_own на основе sender_id
        socketio.emit('new_message', message_data, room=f'chat_{chat_id}')
    except Exception as e:
        print(f"Ошибка отправки WebSocket уведомления о новом сообщении: {str(e)}")

def broadcast_messages_read(chat_id, user_id):
    """Отправка уведомления о прочтении сообщений через WebSocket"""
    try:
        socketio.emit('messages_read', {
            'chat_id': chat_id,
            'user_id': user_id
        }, room=f'chat_{chat_id}')
    except Exception as e:
        print(f"Ошибка отправки WebSocket уведомления о прочтении сообщений: {str(e)}")

@socketio.on('join_profile_room')
def handle_join_profile_room(data):
    """Присоединение к комнате профиля для отслеживания подписчиков"""
    user_id = data.get('user_id')
    if user_id:
        join_room(f'profile_{user_id}')
        emit('joined_profile_room', {'message': 'Присоединились к отслеживанию профиля'})

@socketio.on('leave_profile_room')
def handle_leave_profile_room(data):
    """Покидание комнаты профиля"""
    user_id = data.get('user_id')
    if user_id:
        leave_room(f'profile_{user_id}')
        emit('left_profile_room', {'message': 'Покинули отслеживание профиля'})

@socketio.on('join_chat_room')
def handle_join_chat_room(data):
    """Присоединение к комнате чата"""
    chat_id = data.get('chat_id')
    if chat_id:
        join_room(f'chat_{chat_id}')
        emit('joined_chat_room', {'message': 'Присоединились к чату'})

@socketio.on('leave_chat_room')
def handle_leave_chat_room(data):
    """Покидание комнаты чата"""
    chat_id = data.get('chat_id')
    if chat_id:
        leave_room(f'chat_{chat_id}')
        emit('left_chat_room', {'message': 'Покинули чат'})

@socketio.on('typing_start')
def handle_typing_start(data):
    """Обработчик начала печати"""
    chat_id = data.get('chat_id')
    session_token = request.cookies.get('session_token')
    
    if session_token and chat_id:
        user = get_user_by_session(session_token)
        if user:
            emit('user_typing', {
                'chat_id': chat_id,
                'user_id': user['id'],
                'user_name': f"{user['first_name']} {user['last_name']}".strip()
            }, room=f'chat_{chat_id}', include_self=False)

@socketio.on('typing_stop')
def handle_typing_stop(data):
    """Обработчик остановки печати"""
    chat_id = data.get('chat_id')
    session_token = request.cookies.get('session_token')
    
    if session_token and chat_id:
        user = get_user_by_session(session_token)
        if user:
            emit('user_stopped_typing', {
                'chat_id': chat_id,
                'user_id': user['id'],
                'user_name': f"{user['first_name']} {user['last_name']}".strip()
            }, room=f'chat_{chat_id}', include_self=False)

@socketio.on('message_deleted')
def handle_message_deleted(data):
    """Обработчик удаления сообщения через WebSocket"""
    message_id = data.get('message_id')
    chat_id = data.get('chat_id')
    delete_type = data.get('delete_type')
    user_id = data.get('user_id')
    
    if message_id and chat_id:
        # Отправляем уведомление всем участникам чата
        emit('message_deleted', {
            'message_id': message_id,
            'chat_id': chat_id,
            'delete_type': delete_type,
            'user_id': user_id
        }, room=f'chat_{chat_id}')

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=22333, debug=True)
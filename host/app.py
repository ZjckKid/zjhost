# IMPORTS

# Standard
import json
import logging
import mimetypes
import os
import secrets
import shutil
import string
import sys
import time
import traceback
import hashlib
import hmac
import base64
from functools import lru_cache, wraps
from collections import Counter
from datetime import datetime, timedelta
from functools import wraps
from io import BytesIO
from urllib.parse import parse_qsl, quote, unquote, urlparse

# Third-party
import chardet
import pygments
import qrcode
import requests
from dotenv import load_dotenv
from flask import (
    Flask, Response, abort, flash, g, jsonify, redirect, render_template,
    request, send_file, send_from_directory, session, url_for,
)
from PIL import Image
from pdf2image import convert_from_bytes
from pygments import formatters, lexers
from pygments.util import ClassNotFound
from werkzeug.utils import safe_join, secure_filename

# Local
from module_loader import ModuleLoader
from json_manager import load_json, update_json, save_json, update_json


# APP SETUP & CONFIGURATION

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY")

# Сonfiguration 
app.config['FILES_FOLDER'] = os.path.abspath('host/files')
app.config['SKINS_FOLDER'] = os.path.abspath('host/skins')
app.config['PRIVATE_FILES_FOLDER'] = os.path.abspath('host/privatefiles')
app.config['PHOTOS_FOLDER'] = os.path.abspath('photos')
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024  # 500 MB

app.config['SESSION_PERMANENT'] = False
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)
app.config['SESSION_COOKIE_SECURE'] = False
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

PRIVATE_FILES_DB = "bot_data/private_files.json"
ADMIN_CODES_DB = "bot_data/admin_codes.json"
USERS_DB = "bot_data/users.json"
CODES_DB = "bot_data/codes.json"
DOWNLOADS_LOG = "bot_data/downloads.json"

PER_PAGE_PUBLIC = 12
PER_PAGE_ADMIN = 15
LOGIN_CODE_LENGTH = 6
LOGIN_CODE_TTL = 600  # seconds

# Public base URL used in robots.txt / sitemap.xml
SITE_URL = os.getenv("SITE_URL", "").rstrip("/")

# Ensure required folders exist 
os.makedirs(app.config['FILES_FOLDER'], exist_ok=True)
os.makedirs(app.config['SKINS_FOLDER'], exist_ok=True)
os.makedirs(app.config['PRIVATE_FILES_FOLDER'], exist_ok=True)
os.makedirs("bot_data", exist_ok=True)


# Telegram skin bot 
def resolve_telegram_bot_username(token):
    """Resolve the Telegram bot username from its token (used in templates)."""
    if not token:
        return None
    try:
        response = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=10, proxies={"http": None, "https": None, "all": None})
        response.raise_for_status()
        return response.json().get('result', {}).get('username')
    except Exception as e:
        app.logger.warning(f"Unable to resolve bot username from token: {e}")
        return None


SKIN_TELEGRAM_TOKEN = os.getenv("SKIN_TELEGRAM_TOKEN")
SKIN_BOT_USERNAME = resolve_telegram_bot_username(SKIN_TELEGRAM_TOKEN)
SKIN_BOT_LINK = f"https://t.me/{SKIN_BOT_USERNAME}" if SKIN_BOT_USERNAME else None
SKIN_BOT_DISPLAY = f"@{SKIN_BOT_USERNAME}" if SKIN_BOT_USERNAME else "Telegram bot"
SKIN_UPLOAD_MAX_BYTES = 2 * 1024 * 1024

# MIME types 
mimetypes.init()
for _mime, _ext in [
    ('text/markdown', '.md'),
    ('text/x-python', '.py'),
    ('text/x-java', '.java'),
    ('text/x-c++', '.cpp'),
    ('text/x-c', '.c'),
    ('text/x-javascript', '.js'),
    ('text/x-html', '.html'),
    ('text/x-css', '.css'),
    ('text/x-php', '.php'),
    ('text/x-ruby', '.rb'),
    ('text/x-shellscript', '.sh'),
    ('text/x-sql', '.sql'),
    ('text/x-xml', '.xml'),
    ('text/x-yaml', '.yml'),
    ('text/x-yaml', '.yaml'),
    ('text/x-json', '.json'),
    ('video/x-matroska', '.mkv'),
    ('video/mp4', '.mp4'),
    ('video/x-msvideo', '.avi'),
    ('video/quicktime', '.mov'),
    ('video/webm', '.webm'),
]:
    mimetypes.add_type(_mime, _ext)

# Plugin modules 
module_loader = ModuleLoader(app)
module_loader.load_all()


# FILE TYPE CONSTANTS

ARCHIVE_EXTS = ['.zip', '.rar', '.7z', '.tar', '.gz', '.bz2', '.xz', '.tgz', '.tar.gz', '.tar.bz2']
VIDEO_EXTS = ['.mp4', '.avi', '.mov', '.wmv', '.mkv', '.webm', '.flv', '.m4v']
IMAGE_EXTS = ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.svg', '.webp']
AUDIO_EXTS = ['.mp3', '.wav', '.ogg', '.flac', '.m4a', '.aac']
TEXT_EXTS = [
    '.txt', '.md', '.log', '.py', '.js', '.html', '.css', '.php', '.java',
    '.cpp', '.c', '.rb', '.sh', '.sql', '.xml', '.yml', '.yaml', '.json',
]

# Icon -> extensions
_ICON_GROUPS = {
    'fa-file-pdf': ['pdf'],
    'fa-file-word': ['doc', 'docx'],
    'fa-file-excel': ['xls', 'xlsx'],
    'fa-file-powerpoint': ['ppt', 'pptx'],
    'fa-file-archive': ['zip', 'rar', '7z', 'tar', 'gz'],
    'fa-file-image': ['jpg', 'jpeg', 'png', 'gif', 'bmp', 'svg', 'webp'],
    'fa-file-audio': ['mp3', 'wav', 'ogg', 'flac'],
    'fa-file-video': ['mp4', 'avi', 'mov', 'wmv', 'mkv', 'webm'],
    'fa-file-code': ['py', 'js', 'html', 'css', 'php', 'java', 'cpp', 'c', 'rb',
                     'sh', 'sql', 'xml', 'yml', 'yaml', 'json'],
    'fa-file-alt': ['txt', 'md', 'log'],
}

# Color -> extensions
_COLOR_GROUPS = {
    'text-red-500': ['pdf', 'java', 'rb'],
    'text-blue-500': ['doc', 'docx', 'jpg', 'jpeg', 'png', 'gif', 'bmp', 'svg',
                      'webp', 'css', 'cpp', 'c', 'sql'],
    'text-green-500': ['xls', 'xlsx', 'py', 'sh'],
    'text-orange-500': ['ppt', 'pptx', 'html', 'xml'],
    'text-purple-500': ['zip', 'rar', '7z', 'tar', 'gz', 'php', 'yml', 'yaml'],
    'text-yellow-500': ['mp3', 'wav', 'ogg', 'flac', 'js', 'json'],
    'text-pink-500': ['mp4', 'avi', 'mov', 'wmv', 'mkv', 'webm'],
    'text-gray-500': ['txt', 'md', 'log'],
}

FILE_ICONS = {ext: icon for icon, exts in _ICON_GROUPS.items() for ext in exts}
FILE_COLORS = {ext: color for color, exts in _COLOR_GROUPS.items() for ext in exts}


# HELPERS: STORAGE (JSON DB, DOWNLOAD LOG)

def log_download(filename, file_type='regular', user_ip=None):
    """Record a download (count, timestamps, unique IPs) in the downloads log."""
    try:
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        logs = load_json(DOWNLOADS_LOG)

        entry = logs.setdefault(filename, {
            'count': 0,
            'first_download': now,
            'type': file_type
        })
        entry['count'] += 1
        entry['last_download'] = now

        if user_ip:
            ips = entry.setdefault('ips', [])
            if user_ip not in ips:
                ips.append(user_ip)

        save_json(DOWNLOADS_LOG, logs)
    except Exception as e:
        app.logger.error(f"Error logging download: {str(e)}")

def load_public_downloads():
    return {
        name: data
        for name, data in load_json(DOWNLOADS_LOG).items()
        if data.get('type') != 'private'
    }

# HELPERS: FORMATTING & FILE TYPE DETECTION

def format_file_size(size):
    """Format a byte count as a human-readable string."""
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} PB"


def get_file_icon(file_type):
    """Return the Font Awesome icon class for a file type."""
    return FILE_ICONS.get(file_type.lower(), 'fa-file')


def get_file_color(file_type):
    """Return the Tailwind color class for a file type."""
    return FILE_COLORS.get(file_type.lower(), 'text-gray-500')


def _has_ext(file_path, extensions):
    """Check whether the file's extension is in the given list."""
    return os.path.splitext(file_path)[1].lower() in extensions


def is_archive_file(file_path):
    """Check whether the file is an archive."""
    return _has_ext(file_path, ARCHIVE_EXTS)


def is_image_file(file_path):
    """Check whether the file is an image."""
    return _has_ext(file_path, IMAGE_EXTS)


def is_audio_file(file_path):
    """Check whether the file is audio."""
    return _has_ext(file_path, AUDIO_EXTS)


def is_video_file(file_path):
    """Check whether the file is a video (by MIME type or extension)."""
    mime, _ = mimetypes.guess_type(file_path)
    if mime and mime.startswith('video'):
        return True
    return _has_ext(file_path, VIDEO_EXTS)


def is_text_file(file_path):
    """Check whether the file is text (by MIME type, extension, or content sniffing)."""
    if is_archive_file(file_path):
        return False

    mime, _ = mimetypes.guess_type(file_path)
    if mime and mime.startswith('text'):
        return True
    if _has_ext(file_path, TEXT_EXTS):
        return True

    try:
        with open(file_path, 'rb') as f:
            if chardet.detect(f.read(2048))['encoding']:
                return True
    except Exception:
        pass
    return False


def detect_encoding(file_path):
    """Detect the file's text encoding, falling back to utf-8 / windows-1251 / latin1."""
    with open(file_path, 'rb') as f:
        result = chardet.detect(f.read(4096))

    encoding = result['encoding']
    if encoding and encoding.lower() not in ['ascii', 'unknown']:
        return encoding

    for fallback in ('utf-8', 'windows-1251'):
        try:
            with open(file_path, 'r', encoding=fallback) as test:
                test.read()
            return fallback
        except Exception:
            continue
    return 'latin1'


def get_best_lexer(filename, content=''):
    """Pick the best Pygments lexer by filename, then by content, then plain text."""
    try:
        return lexers.get_lexer_for_filename(filename, content)
    except ClassNotFound:
        try:
            return lexers.guess_lexer(content)
        except ClassNotFound:
            return lexers.get_lexer_by_name('text')



# HELPERS: FILE INFO, PREVIEW & LISTING


def get_file_info(filename, folder='files'):
    """Collect metadata about a file in the files or skins folder (None if missing)."""
    try:
        decoded_name = unquote(filename)
        base_folder = app.config['SKINS_FOLDER'] if folder == 'skins' else app.config['FILES_FOLDER']
        raw_path = safe_join(base_folder, decoded_name)

        if not os.path.isfile(raw_path):
            return None

        safe_name = secure_filename(decoded_name)
        file_type = safe_name.split('.')[-1].lower() if '.' in safe_name else 'unknown'
        mime_type, _ = mimetypes.guess_type(safe_name)
        file_size = os.path.getsize(raw_path)
        upload_timestamp = os.path.getctime(raw_path)

        is_text = is_text_file(raw_path)
        is_video = is_video_file(raw_path)
        is_image = is_image_file(raw_path)
        is_audio = is_audio_file(raw_path)
        is_archive = is_archive_file(raw_path)

        # Count lines for pure text files only
        line_count = 0
        if is_text and not (is_video or is_image or is_audio or is_archive):
            try:
                with open(raw_path, 'r', encoding=detect_encoding(raw_path)) as f:
                    line_count = sum(1 for _ in f)
            except Exception:
                line_count = 0

        downloads_log = load_public_downloads()

        return {
            'original_name': decoded_name,
            'safe_name': safe_name,
            'size': file_size,
            'formatted_size': format_file_size(file_size),
            'type': file_type,
            'mime_type': mime_type or 'application/octet-stream',
            'path': raw_path,
            'upload_date': datetime.fromtimestamp(upload_timestamp).strftime('%Y-%m-%d %H:%M:%S'),
            'upload_timestamp': upload_timestamp,
            'icon': get_file_icon(file_type),
            'color': get_file_color(file_type),
            'line_count': line_count,
            'is_text': is_text,
            'is_video': is_video,
            'is_image': is_image,
            'is_audio': is_audio,
            'is_archive': is_archive,
            'download_count': downloads_log.get(decoded_name, {}).get('count', 0),
            'folder': folder
        }
    except Exception as e:
        app.logger.error(f"Error processing {filename}: {str(e)}")
        return None


def get_file_preview(file_info):
    """Build a short preview descriptor (type + optional content) for a file."""
    try:
        # Binary / media types: the template renders these itself
        if file_info['is_archive']:
            return {'type': 'archive', 'content': None}
        if file_info['is_video']:
            return {'type': 'video', 'content': None}
        if file_info.get('is_audio'):
            return {'type': 'audio', 'content': None}

        # Text / code: first 2 KB, syntax-highlighted
        if file_info['is_text']:
            encoding = detect_encoding(file_info['path'])
            with open(file_info['path'], 'r', encoding=encoding, errors='replace') as f:
                content = f.read(2048)
            try:
                lexer = get_best_lexer(file_info['original_name'], content)
                formatter = formatters.HtmlFormatter(style='monokai')
                return {
                    'type': 'code',
                    'content': pygments.highlight(content, lexer, formatter),
                    'style': formatter.get_style_defs('.highlight')
                }
            except Exception:
                return {'type': 'text', 'content': content}

        # PDF preview
        if file_info['type'] == 'pdf':
            return {'type': 'pdf', 'content': None}
        if is_image_file(file_info['path']):
            return {'type': 'image', 'content': None}

        return {'type': 'unknown', 'content': None}
    except Exception as e:
        app.logger.error(f"Error generating preview for {file_info['original_name']}: {str(e)}")
        return {'type': 'error', 'content': str(e)}


def get_list_params():
    """Parse the page/search/sort/type query params shared by file listings."""
    return {
        'page': max(request.args.get('page', 1, type=int), 1),
        'search_query': request.args.get('search', ''),
        'sort_by': request.args.get('sort', 'date'),
        'sort_order': request.args.get('order', 'desc'),
        'file_type': request.args.get('type', ''),
    }


def get_paginated_files(page, per_page=12, search_query='', sort_by='date', sort_order='desc', file_type=''):
    """Return a filtered, sorted, paginated list of public files (skins excluded)."""
    try:
        # Collect file info for every visible file
        files_dir = app.config['FILES_FOLDER']
        all_files = []
        for f in os.listdir(files_dir):
            try:
                full_path = safe_join(files_dir, f)
                if os.path.isfile(full_path) and not f.startswith('.'):
                    file_info = get_file_info(unquote(f), 'files')
                    if file_info:
                        all_files.append(file_info)
            except Exception as e:
                app.logger.error(f"Помилка обробки файлу {f}: {str(e)}")

        # Filter
        if search_query:
            all_files = [f for f in all_files if search_query.lower() in f['original_name'].lower()]
        if file_type:
            all_files = [f for f in all_files if f['type'].lower() == file_type.lower()]

        # Sort (upload timestamp is the tie-breaker)
        def timestamp(x):
            return x.get('upload_timestamp', 0)

        sort_keys = {
            'name': lambda x: (x['original_name'].lower(), timestamp(x)),
            'size': lambda x: (x['size'], timestamp(x)),
            'type': lambda x: (x['type'].lower(), x['original_name'].lower(), timestamp(x)),
        }
        all_files.sort(key=sort_keys.get(sort_by, timestamp), reverse=(sort_order == 'desc'))

        # Paginate
        total = len(all_files)
        start_idx = (page - 1) * per_page

        return {
            'files': all_files[start_idx:start_idx + per_page],
            'total': total,
            'page': page,
            'per_page': per_page,
            'total_pages': (total + per_page - 1) // per_page,
            'file_types': sorted({f['type'] for f in all_files})
        }
    except Exception as e:
        app.logger.error(f"Pagination error: {str(e)}")
        return {'files': [], 'total': 0, 'page': 1, 'per_page': per_page, 'total_pages': 0, 'file_types': []}


# HELPERS: UPLOADS & REMOTE DOWNLOADS

def generate_file_password():
    """Generate a random 12-character password for a private file."""
    return ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(12))


def get_unique_filename(folder, filename):
    """Append _1, _2, ... to the filename until it no longer exists in the folder."""
    candidate = filename
    name, ext = os.path.splitext(filename)
    counter = 1
    while os.path.exists(os.path.join(folder, candidate)):
        candidate = f"{name}_{counter}{ext}"
        counter += 1
    return candidate


def download_file_from_url(url, filename=None):
    """Download a file from a URL into the files folder. Returns (success, filename_or_error)."""
    try:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False, "Некоректний URL"

        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }

        # Request 
        try:
            response = requests.get(url, headers=headers, stream=True, timeout=30, proxies={"http": None, "https": None, "all": None})
            response.raise_for_status()
        except requests.Timeout:
            return False, "Час запиту вичерпано (30 секунд)"
        except requests.ConnectionError:
            return False, "Помилка подключення до сервера"
        except requests.HTTPError:
            if response.status_code == 404:
                return False, "Файл не знайдено (404)"
            elif response.status_code == 403:
                return False, "Доступ заборонено (403)"
            return False, f"Помилка HTTP {response.status_code}"
        except requests.RequestException as e:
            return False, f"Помилка завантаження: {str(e)}"

        # Resolve filename 
        if not filename:
            content_disposition = response.headers.get('content-disposition')
            if content_disposition and 'filename=' in content_disposition:
                filename = content_disposition.split('filename=')[1].strip('"').strip("'")
            else:
                filename = os.path.basename(parsed.path) or 'downloaded_file'

        safe_filename = secure_filename(filename)
        if not safe_filename:
            safe_filename = f"file_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        # Size check (based on the Content-Length header) 
        content_length = response.headers.get('content-length')
        if content_length:
            try:
                file_size = int(content_length)
                max_size = app.config['MAX_CONTENT_LENGTH']
                if file_size > max_size:
                    return False, f"Файл занадто великий ({file_size / (1024*1024):.1f} MB > {max_size / (1024*1024):.0f} MB)"
            except ValueError:
                pass

        # Save to disk 
        safe_filename = get_unique_filename(app.config['FILES_FOLDER'], safe_filename)
        file_path = os.path.join(app.config['FILES_FOLDER'], safe_filename)

        try:
            with open(file_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
            return True, safe_filename
        except IOError as e:
            # Remove the partially written file
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                except Exception:
                    pass
            return False, f"Помилка запису файлу: {str(e)}"

    except requests.RequestException as e:
        return False, f"Помилка завантаження: {str(e)}"
    except Exception as e:
        app.logger.error(f"Error in download_file_from_url: {str(e)}")
        return False, f"Помилка: {str(e)}"

# HELPERS: SKIN BOT

@lru_cache(maxsize=512)
def _skin_base64(path, mtime):
    with open(path, 'rb') as f:
        return base64.b64encode(f.read()).decode('ascii')

VZGE_URL = "https://vzge.me/{mode}/{size}/{data}"

def get_skin_render_url(filename, mode='bust', size=256):
    path = safe_join(app.config['SKINS_FOLDER'], filename)
    if not path or not os.path.isfile(path):
        return None
    data = _skin_base64(path, os.path.getmtime(path))
    return VZGE_URL.format(mode=mode, size=size, data=data)

def validate_telegram_init_data(init_data, max_age=86400):
    if not init_data or not SKIN_TELEGRAM_TOKEN:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop('hash', None)
        if not received_hash:
            return None

        check_string = '\n'.join(f"{key}={value}" for key, value in sorted(pairs.items()))
        secret_key = hmac.new(b'WebAppData', SKIN_TELEGRAM_TOKEN.encode(), hashlib.sha256).digest()
        calculated = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()

        if not hmac.compare_digest(calculated, received_hash):
            return None
        if time.time() - int(pairs.get('auth_date', 0)) > max_age:
            return None

        user = json.loads(pairs.get('user', 'null'))
        return user if isinstance(user, dict) and 'id' in user else None
    except Exception:
        return None


def telegram_auth_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        header = request.headers.get('Authorization', '')
        user = validate_telegram_init_data(header[4:] if header.startswith('tma ') else '')
        if not user:
            return jsonify({'success': False, 'message': 'Unauthorized'}), 401
        g.tg_user = user
        return f(*args, **kwargs)
    return decorated_function


def get_skin_b64(filename):
    path = safe_join(app.config['SKINS_FOLDER'], filename)
    if not path or not os.path.isfile(path):
        return None
    return _skin_base64(path, os.path.getmtime(path))


def serialize_skin(skin):
    filename = skin.get('filename', '')
    b64 = get_skin_b64(filename) if filename else None
    if not b64:
        return None
    return {
        'filename': filename,
        'link': get_site_url() + url_for('download_skin', filename=filename),
        'b64': b64,
        'upload_date': skin.get('upload_date', ''),
    }


def process_skin_image(raw):
    image = Image.open(BytesIO(raw))
    if image.format != 'PNG':
        raise ValueError('Потрібен PNG файл')
    if image.size[0] > 128 or image.size[1] > 128:
        raise ValueError('Максимальна роздільність 128x128')
    if image.size != (64, 64):
        image = image.resize((64, 64), Image.Resampling.LANCZOS)

    image = image.convert('RGBA')
    pixels = image.load()
    for y in range(64):
        for x in range(64):
            if pixels[x, y][:3] == (255, 255, 255):
                pixels[x, y] = (255, 255, 255, 0)

    output = BytesIO()
    image.save(output, format='PNG', optimize=True)
    return output.getvalue()


def delete_user_skin(user_id, filename):
    user_id_str = str(user_id)

    def remove(users):
        user = users.get(user_id_str)
        if user is None:
            return 'Користувач не знайдений'
        skins = user.get('skins', [])
        remaining = [s for s in skins if s.get('filename') != filename]
        if len(remaining) == len(skins):
            return 'Скін не знайдено'
        user['skins'] = remaining
        return None

    error = update_json(USERS_DB, remove)
    if error:
        return error

    path = safe_join(app.config['SKINS_FOLDER'], filename)
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError as e:
        app.logger.error(f"Error deleting file: {str(e)}")
    return None


# HELPERS: STATISTICS

def get_disk_usage():
    """Return disk usage of the working directory (container-friendly), or None on failure."""
    try:
        total, used, free = shutil.disk_usage(os.getcwd())
        return {
            'total': total,
            'used': used,
            'free': free,
            'percent': (used / total) * 100
        }
    except Exception:
        return None


def get_dashboard_stats():
    """Collect file, download and disk statistics for the admin dashboard."""
    try:
        stats = {
            'total_files': 0,
            'total_size': 0,
            'total_downloads': 0,
            'file_types': {},
            'recent_uploads': [],
            'top_downloads': [],
            'disk_usage': get_disk_usage()
        }

        # Files: count, total size, per-extension counts
        files_dir = app.config['FILES_FOLDER']
        for f in os.listdir(files_dir):
            try:
                full_path = safe_join(files_dir, f)
                if os.path.isfile(full_path) and not f.startswith('.'):
                    stats['total_files'] += 1
                    stats['total_size'] += os.path.getsize(full_path)

                    ext = os.path.splitext(f)[1].lower()[1:]
                    if ext:
                        stats['file_types'][ext] = stats['file_types'].get(ext, 0) + 1
            except Exception:
                pass

        # Downloads: total and top 5
        downloads_log = load_public_downloads()
        stats['total_downloads'] = sum(data.get('count', 0) for data in downloads_log.values())

        top_files = sorted(downloads_log.items(), key=lambda x: x[1].get('count', 0), reverse=True)[:5]
        stats['top_downloads'] = [
            {'filename': filename, 'count': data.get('count', 0)}
            for filename, data in top_files
        ]

        stats['formatted_size'] = format_file_size(stats['total_size'])
        return stats
    except Exception as e:
        app.logger.error(f"Stats error: {str(e)}")
        return None



# AUTH DECORATORS


def login_required(f):
    """Restrict a route to a logged-in admin."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated_function


def skinbot_required(f):
    """Restrict a route to a logged-in SkinBot user."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('skinbot_user_id'):
            return redirect(url_for('skinbot_login'))
        return f(*args, **kwargs)
    return decorated_function



# ERROR HANDLERS


@app.errorhandler(404)
def not_found_error(error):
    return render_template('404.html'), 404


@app.errorhandler(500)
def internal_error(error):
    return render_template('error.html', message="Внутрішня помилка сервера"), 500


# ROUTES: PUBLIC PAGES

@app.route('/')
def index():
    """Public file listing."""
    try:
        params = get_list_params()
        result = get_paginated_files(per_page=PER_PAGE_PUBLIC, **params)
        params['page'] = result['page']

        return render_template(
            'index.html',
            **params,
            files=result['files'],
            total_pages=result['total_pages'],
            file_types=result['file_types'],
            is_logged_in=session.get('logged_in', False),
            is_skinbot_logged=session.get('skinbot_user_id') is not None
        )
    except Exception as e:
        app.logger.error(f"Index route error: {str(e)}")
        return render_template('error.html', message="Помилка завантаження файлів"), 500


@app.route('/index')
def index_index():
    """Alias of the public file listing."""
    return index()


@app.route('/photo/<path:filename>')
def photo(filename):
    """Serve an image from the photos folder."""
    try:
        path = safe_join(app.config['PHOTOS_FOLDER'], filename)
        if not os.path.exists(path):
            abort(404)
        return send_from_directory(app.config['PHOTOS_FOLDER'], filename)
    except Exception:
        abort(404)



# ROUTES: DOWNLOAD & PREVIEW


@app.route('/download/<path:filename>')
def download_file(filename):
    """Download (or inline-preview) a public file."""
    try:
        decoded_name = unquote(filename)
        path = safe_join(app.config['FILES_FOLDER'], decoded_name)
        if not os.path.exists(path):
            return render_template('404.html'), 404

        # ?preview=... serves the file inline and skips download logging
        preview = request.args.get('preview')
        as_attachment = preview is None

        if preview is None:
            log_download(decoded_name, 'regular', request.remote_addr)

        response = send_from_directory(
            app.config['FILES_FOLDER'],
            filename,
            as_attachment=as_attachment
        )

        # Correct content types for web fonts
        if filename.endswith(".woff2"):
            response.headers["Content-Type"] = "font/woff2"
        elif filename.endswith(".ttf"):
            response.headers["Content-Type"] = "font/ttf"

        # CORS (allows fonts/assets to be loaded cross-origin)
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "*"

        return response
    except Exception as e:
        app.logger.error(f"Download error: {str(e)}")
        return render_template('404.html'), 404


@app.route('/download/skin/<path:filename>')
def download_skin(filename):
    """Download (or inline-preview) a skin."""
    try:
        decoded_name = unquote(filename)
        path = safe_join(app.config['SKINS_FOLDER'], decoded_name)
        if not path or not os.path.exists(path):
            return render_template('404.html'), 404

        preview = request.args.get('preview')

        if preview == '':
            render_url = get_skin_render_url(decoded_name, 'full', 384)
            if render_url:
                return redirect(render_url)

        as_attachment = preview is None

        if as_attachment:
            log_download(decoded_name, 'skin', request.remote_addr)

        return send_from_directory(app.config['SKINS_FOLDER'], filename, as_attachment=as_attachment)
    except Exception as e:
        app.logger.error(f"Skin download error: {str(e)}")
        return render_template('404.html'), 404


@app.route('/preview/<path:filename>')
def preview_file(filename):
    """Preview page for a public file."""
    try:
        file_info = get_file_info(filename, 'files')
        if not file_info:
            return render_template('404.html'), 404

        return render_template('preview.html',
                               file=file_info,
                               preview=get_file_preview(file_info),
                               is_logged_in=session.get('logged_in', False))
    except Exception as e:
        app.logger.error(f"Preview error: {str(e)}")
        return render_template('404.html'), 404


@app.route('/preview/skin/<path:filename>')
def preview_skin(filename):
    """Preview page for a skin."""
    try:
        file_info = get_file_info(filename, 'skins')
        if not file_info:
            return render_template('404.html'), 404

        return render_template('preview.html',
                               file=file_info,
                               preview=get_file_preview(file_info),
                               is_logged_in=session.get('logged_in', False))
    except Exception as e:
        app.logger.error(f"Skin preview error: {str(e)}")
        return render_template('404.html'), 404


@app.route('/preview/pdf/<filename>')
def preview_pdf(filename):
    """Render the first page of a PDF as a JPEG thumbnail."""
    file_path = safe_join(app.config['FILES_FOLDER'], filename)
    if not os.path.exists(file_path):
        abort(404)

    try:
        with open(file_path, 'rb') as f:
            images = convert_from_bytes(f.read())

        img_io = BytesIO()
        images[0].save(img_io, 'JPEG', quality=70)
        img_io.seek(0)

        return send_file(img_io, mimetype='image/jpeg')
    except Exception as e:
        app.logger.error(f"PDF preview error: {str(e)}")
        abort(500)


@app.route('/preview/full/<path:filename>')
def preview_full_file(filename):
    """Full-size file preview (complete highlighted source for text files)."""
    folder = request.args.get('folder', 'files')
    file_info = get_file_info(filename, folder)
    if not file_info:
        abort(404)

    preview_type = 'unknown'
    content = None
    style = ''

    if file_info['is_text']:
        preview_type = 'code'
        encoding = detect_encoding(file_info['path'])
        try:
            with open(file_info['path'], 'r', encoding=encoding, errors='replace') as f:
                content = f.read()
            lexer = get_best_lexer(file_info['original_name'], content)
            formatter = formatters.HtmlFormatter(style='monokai', linenos='table')
            content = pygments.highlight(content, lexer, formatter)
            style = formatter.get_style_defs('.highlight')
        except Exception:
            # Highlighting failed: fall back to raw text
            preview_type = 'text'
            try:
                with open(file_info['path'], 'r', encoding=encoding, errors='replace') as f:
                    content = f.read()
            except Exception as e:
                return render_template('error.html', message=str(e)), 500
    elif file_info['type'] == 'pdf':
        preview_type = 'pdf'
    elif file_info['is_image']:
        preview_type = 'image'
    elif file_info['is_video']:
        preview_type = 'video'
    elif file_info.get('is_audio'):
        preview_type = 'audio'
    elif file_info['is_archive']:
        preview_type = 'archive'

    return render_template('preview_full.html',
                           file=file_info,
                           content=content,
                           style=style,
                           preview_type=preview_type,
                           is_logged_in=session.get('logged_in', False))


@app.route('/qrcode/<path:filename>')
def generate_qr(filename):
    """Generate a QR code PNG linking to a file's download URL."""
    try:
        file_url = url_for('download_file', filename=filename, _external=True)

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=10,
            border=4,
        )
        qr.add_data(file_url)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")
        img_io = BytesIO()
        img.save(img_io, 'PNG')
        img_io.seek(0)

        return send_file(img_io, mimetype='image/png')
    except Exception as e:
        app.logger.error(f"QR generation error: {str(e)}")
        abort(500)


# ROUTES: SEO (robots.txt, sitemap.xml)

def get_site_url():
    """Public base URL without a trailing slash (SITE_URL or current host)."""
    if SITE_URL:
        return SITE_URL
    scheme = request.headers.get('X-Forwarded-Proto', request.scheme)
    host = request.headers.get('X-Forwarded-Host', request.host)
    return f"{scheme}://{host}".rstrip('/')


def get_newest_mtime(paths=(), folder=None):
    """Newest mtime among the given files and, optionally, a folder's files."""
    newest = None

    for path in paths:
        try:
            if os.path.exists(path):
                mtime = os.path.getmtime(path)
                newest = mtime if newest is None else max(newest, mtime)
        except OSError:
            continue

    if folder:
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_file() and not entry.name.startswith('.'):
                            mtime = entry.stat().st_mtime
                            newest = mtime if newest is None else max(newest, mtime)
                    except OSError:
                        continue
        except OSError:
            pass

    return newest


@app.route('/robots.txt')
def robots_txt():
    robots_content = f"""
User-agent: *

Allow: /

Allow: /skinbot/login

Allow: /preview/

Disallow: /admin
Disallow: /admin/
Disallow: /admin_login
Disallow: /logout

Disallow: /admin/private_files
Disallow: /p/

Disallow: /skinbot/logout

Disallow: /preview/skin/
Disallow: /download/skin/
Disallow: /download/

Disallow: /*?

Sitemap: {get_site_url()}/sitemap.xml"""

    return Response(robots_content, mimetype='text/plain')


@app.route('/sitemap.xml')
def sitemap_xml():
    base = get_site_url()
    host_dir = os.path.dirname(os.path.abspath(__file__))
    templates = os.path.join(host_dir, 'templates')

    pages = [
        {
            'loc': f'{base}/',
            'lastmod': get_newest_mtime(
                [os.path.join(templates, 'index.html')],
                folder=app.config['FILES_FOLDER'],
            ),
            'changefreq': 'daily',
            'priority': '1.0',
        },
        {
            'loc': f'{base}/skinbot/login',
            'lastmod': get_newest_mtime([os.path.join(templates, 'skinbot_login.html')]),
            'changefreq': 'monthly',
            'priority': '0.6',
        },
    ]

    for name, info in sorted(module_loader.loaded_modules.items()):
        if info.get('visibility') != 'public':
            continue

        module_dir = os.path.join(host_dir, 'modules', name)
        pages.append({
            'loc': f"{base}{info['url_prefix']}",
            'lastmod': get_newest_mtime([
                os.path.join(module_dir, 'module.py'),
                os.path.join(module_dir, 'config.json'),
            ]),
            'changefreq': 'monthly',
            'priority': '0.5',
        })

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]

    for page in pages:
        lines.append('  <url>')
        lines.append(f"    <loc>{page['loc']}</loc>")
        if page['lastmod']:
            lastmod = datetime.fromtimestamp(page['lastmod']).strftime('%Y-%m-%d')
            lines.append(f'    <lastmod>{lastmod}</lastmod>')
        lines.append(f"    <changefreq>{page['changefreq']}</changefreq>")
        lines.append(f"    <priority>{page['priority']}</priority>")
        lines.append('  </url>')

    lines.append('</urlset>')

    return Response('\n'.join(lines) + '\n', mimetype='application/xml')


# ROUTES: ADMIN AUTH (TELEGRAM)

@app.route('/login', methods=['GET'])
def login_redirect():
    """Legacy login URL: redirect to the Telegram login page."""
    return redirect(url_for('admin_login'))


@app.route('/admin_login')
def admin_login():
    """Admin login page (Telegram code)."""
    if session.get('logged_in'):
        return redirect(url_for('admin'))
    return render_template('admin_telegram_login.html')


@app.route('/admin_login/request_code', methods=['POST'])
def request_admin_code():
    """Ask the admin bot to send a login code to the admin's Telegram."""
    try:
        sys.path.append(os.path.dirname(__file__))
        from admin_bot import send_admin_code, ADMIN_ID

        code = send_admin_code(ADMIN_ID)

        if code:
            return jsonify({'success': True, 'message': 'Код надіслано в Telegram!'})
        return jsonify({'success': False, 'message': 'Помилка відправки коду'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@app.route('/admin_login/verify', methods=['POST'])
def verify_admin_code():
    """Verify the Telegram login code and start an admin session."""
    try:
        data = request.get_json()
        code = data.get('code', '').upper().strip()

        if not code or len(code) != LOGIN_CODE_LENGTH:
            return jsonify({'success': False, 'message': 'Невірний формат коду'})

        codes = load_json(ADMIN_CODES_DB)

        if code not in codes:
            return jsonify({'success': False, 'message': 'Невірний код'})

        code_data = codes[code]

        if code_data.get('used', False):
            return jsonify({'success': False, 'message': 'Код вже використано'})

        if time.time() - code_data['timestamp'] > LOGIN_CODE_TTL:
            return jsonify({'success': False, 'message': 'Код прострочений'})

        # Burn the code, then log in
        codes[code]['used'] = True
        save_json(ADMIN_CODES_DB, codes)

        session['logged_in'] = True
        session['auth_method'] = 'telegram'

        return jsonify({'success': True})
    except Exception as e:
        app.logger.error(f"Verify admin error: {str(e)}")
        return jsonify({'success': False, 'message': 'Помилка сервера'})


@app.route('/logout')
def logout():
    """Log the admin out."""
    session.pop('logged_in', None)
    session.pop('auth_method', None)
    flash('Ви вийшли з системи', 'info')
    return redirect(url_for('index'))


# ROUTES: ADMIN PANEL (FILES)

@app.route('/admin')
@login_required
def admin():
    """Admin dashboard with file listing and statistics."""
    params = get_list_params()
    stats = get_dashboard_stats()
    result = get_paginated_files(per_page=PER_PAGE_ADMIN, **params)
    params['page'] = result['page']

    return render_template(
        'admin.html',
        **params,
        files=result['files'],
        total_pages=result['total_pages'],
        file_types=result['file_types'],
        total_files=result['total'],
        stats=stats
    )


@app.route('/upload', methods=['POST'])
@login_required
def upload_file():
    """Upload a file to the public files folder."""
    try:
        if 'file' not in request.files:
            return jsonify({'success': False, 'message': 'Файл не вибрано'}), 400

        file = request.files['file']
        if file.filename == '':
            return jsonify({'success': False, 'message': 'Файл не вибрано'}), 400
        if not file:
            return jsonify({'success': False, 'message': 'Помилка обробки файлу'}), 400

        filename = secure_filename(file.filename)
        if not filename:
            filename = f"file_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        # Avoid overwriting an existing file
        filename = get_unique_filename(app.config['FILES_FOLDER'], filename)
        file_path = os.path.join(app.config['FILES_FOLDER'], filename)

        try:
            file.save(file_path)
            return jsonify({
                'success': True,
                'message': f'Файл {filename} успішно завантажено!',
                'filename': filename
            })
        except IOError as e:
            app.logger.error(f"IOError during file save: {str(e)}")
            return jsonify({'success': False, 'message': f'Помилка запису файлу: {str(e)}'}), 500
        except Exception as e:
            app.logger.error(f"Error during file save: {str(e)}")
            return jsonify({'success': False, 'message': f'Помилка: {str(e)}'}), 500
    except Exception as e:
        app.logger.error(f"Error in upload_file: {str(e)}")
        return jsonify({'success': False, 'message': 'Внутрішня помилка сервера'}), 500


@app.route('/upload_url', methods=['POST'])
@login_required
def upload_from_url():
    """Fetch a remote file by URL into the public files folder."""
    url = request.form.get('url', '').strip()
    custom_filename = request.form.get('filename', '').strip()

    if not url:
        return jsonify({'success': False, 'message': 'URL не вказано'}), 400

    success, result = download_file_from_url(url, custom_filename)

    if success:
        return jsonify({
            'success': True,
            'message': f'Файл {result} успішно завантажено по URL!',
            'filename': result
        })
    return jsonify({
        'success': False,
        'message': f'Помилка завантаження: {result}'
    }), 400


@app.route('/delete/<filename>')
@login_required
def delete_file(filename):
    """Delete a single public file."""
    try:
        decoded_name = unquote(filename)
        file_path = safe_join(app.config['FILES_FOLDER'], decoded_name)
        if os.path.exists(file_path):
            os.remove(file_path)
            flash(f'Файл {decoded_name} успішно видалено!', 'success')
        else:
            flash('Файл не знайдено!', 'error')
    except Exception as e:
        flash(f'Помилка видалення файлу: {str(e)}', 'error')

    return redirect(url_for('admin'))


@app.route('/bulk_delete', methods=['POST'])
@login_required
def bulk_delete():
    """Delete several public files at once."""
    try:
        data = request.get_json()
        filenames = data.get('filenames', [])

        deleted = 0
        for filename in filenames:
            try:
                file_path = safe_join(app.config['FILES_FOLDER'], unquote(filename))
                if os.path.exists(file_path):
                    os.remove(file_path)
                    deleted += 1
            except Exception:
                pass

        return jsonify({'success': True, 'message': f'Видалено {deleted} файлів'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
    

# ROUTES: ADMIN PANEL (MODULES & STATS)

@app.route('/admin/modules')
@login_required
def admin_modules():
    """Module management page."""
    configs = module_loader.get_all_configs()
    return render_template('admin_modules.html', modules=configs)


@app.route('/admin/modules/<module_name>/toggle', methods=['POST'])
@login_required
def toggle_module(module_name):
    """Update a module's 'enabled' or 'visibility' setting."""
    data = request.get_json()
    field = data.get('field')   # 'enabled' or 'visibility'
    value = data.get('value')   # True/False or 'public'/'admin'

    if field not in {'enabled', 'visibility'}:
        return jsonify({'success': False, 'message': 'Invalid field'})

    if module_loader.save_config(module_name, {field: value}):
        return jsonify({'success': True, 'message': 'Збережено. Перезапустіть сервер для застосування.'})
    return jsonify({'success': False, 'message': 'Модуль не знайдено'})


@app.route('/admin/stats')
@login_required
def admin_stats():
    """Statistics page: top downloads and file type breakdown."""
    stats = get_dashboard_stats()

    # Top 10 most downloaded files
    downloads_log = load_public_downloads()
    top_downloads = sorted(
        [(name, data.get('count', 0)) for name, data in downloads_log.items()],
        key=lambda x: x[1],
        reverse=True
    )[:10]

    # File type distribution
    files_dir = app.config['FILES_FOLDER']
    file_exts = []
    for f in os.listdir(files_dir):
        try:
            full_path = safe_join(files_dir, f)
            if os.path.isfile(full_path) and not f.startswith('.'):
                file_exts.append(os.path.splitext(f)[1].lower()[1:] or 'unknown')
        except Exception:
            pass

    type_counter = Counter(file_exts)
    total_type_count = sum(type_counter.values())
    type_stats = [
        {'type': t, 'count': c, 'percent': round(c / total_type_count * 100, 1) if total_type_count else 0}
        for t, c in type_counter.most_common(12)
    ]

    return render_template(
        'admin_stats.html',
        stats=stats,
        top_downloads=top_downloads,
        type_stats=type_stats
    )


# ROUTES: PRIVATE FILES

@app.route('/admin/upload_private', methods=['POST'])
@login_required
def upload_private_file():
    """Upload a private file protected by a generated password."""
    try:
        if 'file' not in request.files:
            return jsonify({'success': False, 'message': 'Файл не вибрано'}), 400

        file = request.files['file']
        if file.filename == '':
            return jsonify({'success': False, 'message': 'Файл не вибрано'}), 400
        if not file:
            return jsonify({'success': False, 'message': 'Помилка обробки файлу'}), 400

        filename = secure_filename(file.filename)
        if not filename:
            filename = f"file_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

        file_id = secrets.token_urlsafe(8)
        stored_name = f"private_{file_id}_{filename}"
        file_path = os.path.join(app.config['PRIVATE_FILES_FOLDER'], stored_name)
        password = generate_file_password()

        try:
            file.save(file_path)

            private_files = load_json(PRIVATE_FILES_DB)
            private_files[file_id] = {
                'original_name': filename,
                'stored_name': stored_name,
                'password': password,
                'upload_date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'size': os.path.getsize(file_path),
                'type': filename.split('.')[-1] if '.' in filename else 'unknown'
            }
            save_json(PRIVATE_FILES_DB, private_files)

            return jsonify({
                'success': True,
                'message': 'Приватний файл завантажено!',
                'password': password,
                'file_id': file_id
            })
        except IOError as e:
            app.logger.error(f"IOError during private file save: {str(e)}")
            return jsonify({'success': False, 'message': f'Помилка запису файлу: {str(e)}'}), 500
        except Exception as e:
            app.logger.error(f"Error during private file save: {str(e)}")
            return jsonify({'success': False, 'message': f'Помилка: {str(e)}'}), 500
    except Exception as e:
        app.logger.error(f"Error in upload_private_file: {str(e)}")
        return jsonify({'success': False, 'message': 'Внутрішня помилка сервера'}), 500


@app.route('/admin/private_files')
@login_required
def admin_private_files():
    """List private files (newest first) with their access links."""
    private_files = load_json(PRIVATE_FILES_DB)

    files_list = [
        {
            'id': file_id,
            'name': data['original_name'],
            'password': data['password'],
            'date': data['upload_date'],
            'size': format_file_size(data['size']),
            'type': data['type'],
            'url': url_for('access_private_file', file_id=file_id, _external=True) + f"?p={data['password']}"
        }
        for file_id, data in private_files.items()
    ]

    def parse_private_date(item):
        try:
            return datetime.strptime(item['date'], '%Y-%m-%d %H:%M:%S')
        except Exception:
            return datetime.min

    files_list.sort(key=parse_private_date, reverse=True)

    return render_template('admin_private_files.html', files=files_list)


@app.route('/admin/private/<file_id>/reset_password', methods=['POST'])
@login_required
def reset_private_password(file_id):
    """Generate a new password for a private file."""
    try:
        private_files = load_json(PRIVATE_FILES_DB)

        if file_id not in private_files:
            return jsonify({'success': False, 'message': 'Файл не знайдено'})

        new_password = generate_file_password()
        private_files[file_id]['password'] = new_password
        save_json(PRIVATE_FILES_DB, private_files)

        return jsonify({'success': True, 'password': new_password})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@app.route('/admin/private/<file_id>/delete', methods=['POST'])
@login_required
def delete_private_file(file_id):
    """Delete a private file and its DB record."""
    try:
        private_files = load_json(PRIVATE_FILES_DB)

        if file_id not in private_files:
            return jsonify({'success': False, 'message': 'Файл не знайдено'})

        file_path = os.path.join(app.config['PRIVATE_FILES_FOLDER'], private_files[file_id]['stored_name'])
        if os.path.exists(file_path):
            os.remove(file_path)

        del private_files[file_id]
        save_json(PRIVATE_FILES_DB, private_files)

        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@app.route('/p/<file_id>')
def access_private_file(file_id):
    """Serve a private file if the correct password is passed as ?p=..."""
    try:
        private_files = load_json(PRIVATE_FILES_DB)
        file_data = private_files.get(file_id)
        if file_data is None:
            return render_template('404.html'), 404

        raw_password = request.args.get('p', '')
        password_param, _, extra = raw_password.partition('?')
        preview = 'preview' in request.args or extra.split('=', 1)[0] == 'preview'

        if not password_param or not secrets.compare_digest(password_param, file_data['password']):
            return render_template('404.html'), 404

        file_path = os.path.join(app.config['PRIVATE_FILES_FOLDER'], file_data['stored_name'])
        if not os.path.exists(file_path):
            return render_template('404.html'), 404

        if not preview:
            log_download(f"private:{file_id}", 'private', request.remote_addr)

        return send_file(
            file_path,
            as_attachment=not preview,
            download_name=file_data['original_name']
        )
    except Exception as e:
        app.logger.error(f"Private file access error: {str(e)}")
        return render_template('404.html'), 404


@app.route('/p/<file_id>/verify', methods=['POST'])
def verify_private_password(file_id):
    """Check a private file password and return its download URL."""
    try:
        data = request.get_json()
        password = data.get('password', '')

        private_files = load_json(PRIVATE_FILES_DB)

        if file_id not in private_files:
            return jsonify({'success': False, 'message': 'Файл не знайдено'})

        if password == private_files[file_id]['password']:
            return jsonify({'success': True, 'url': f'/p/{file_id}?p={password}'})
        return jsonify({'success': False, 'message': 'Невірний пароль'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})



# ROUTES: API

@app.route('/api/stats')
def api_stats():
    """Dashboard statistics (admin only)."""
    if not session.get('logged_in'):
        return jsonify({'error': 'Unauthorized'}), 401

    return jsonify(get_dashboard_stats())


@app.route('/api/downloads/<filename>')
def api_file_downloads(filename):
    """Download statistics for a single file (admin only)."""
    if not session.get('logged_in'):
        return jsonify({'error': 'Unauthorized'}), 401

    logs = load_json(DOWNLOADS_LOG)
    return jsonify(logs.get(filename, {}))


# ROUTES: SKINBOT

@app.route("/skinbot/login")
def skinbot_login():
    """SkinBot login page (Telegram code)."""
    if session.get('skinbot_user_id'):
        return redirect(url_for('skinbot_dashboard'))
    return render_template('skinbot_login.html', skinbot_link=SKIN_BOT_LINK, skinbot_display=SKIN_BOT_DISPLAY)


@app.route('/skinbot/verify', methods=['POST'])
def skinbot_verify():
    """Verify the Telegram login code and start a SkinBot session."""
    try:
        data = request.get_json()
        code = data.get('code', '').upper().strip()

        if not code or len(code) != LOGIN_CODE_LENGTH:
            return jsonify({'success': False, 'message': 'Невірний формат коду'})

        codes = load_json(CODES_DB)

        if code not in codes:
            return jsonify({'success': False, 'message': 'Невірний код'})

        code_data = codes[code]

        if code_data.get('used', False):
            return jsonify({'success': False, 'message': 'Код вже використано'})

        if time.time() - code_data.get('timestamp', 0) > LOGIN_CODE_TTL:
            return jsonify({'success': False, 'message': 'Код прострочений'})

        # Burn the code
        codes[code]['used'] = True
        save_json(CODES_DB, codes)

        # Start a persistent session
        session['skinbot_user_id'] = code_data['telegram_id']
        session['skinbot_username'] = code_data['username']
        session.permanent = True

        return jsonify({'success': True})
    except Exception as e:
        app.logger.error(f"Verify error: {str(e)}")
        return jsonify({'success': False, 'message': 'Помилка сервера'})


@app.route('/skinbot')
@skinbot_required
def skinbot_dashboard():
    """SkinBot user dashboard: the user's skins, newest first."""
    try:
        user_id = session.get('skinbot_user_id')
        username = session.get('skinbot_username', 'Unknown')

        if not user_id:
            app.logger.error("No user_id in session")
            return redirect(url_for('skinbot_login'))

        user_id_str = str(user_id)

        def ensure_user(users):
            if user_id_str not in users:
                users[user_id_str] = {'telegram_id': user_id, 'username': username, 'skins': []}
            return users[user_id_str]

        user_data = update_json(USERS_DB, ensure_user)
        skins = user_data['skins'] if isinstance(user_data.get('skins'), list) else []

        # Newest first, with a download link for skins that exist on disk
        skins.sort(key=lambda x: x.get('timestamp', 0), reverse=True)
        for skin in skins:
            filename = skin.get('filename', '')
            local_path = safe_join(app.config['SKINS_FOLDER'], filename)
            skin['preview'] = None
            if filename and local_path and os.path.isfile(local_path):
                skin['link'] = url_for('download_skin', filename=filename, _external=True)
                skin['preview'] = get_skin_render_url(filename)

        handle = '' if username == 'Unknown' else username
        avatar_url = f"https://t.me/i/userpic/320/{quote(handle)}.jpg" if handle else None

        return render_template('skinbot_dashboard.html',
                               username=username,
                               user_id=user_id,
                               display_name=user_data.get('name') or handle or username,
                               handle=handle,
                               avatar_url=avatar_url,
                               skins=skins,
                               skinbot_link=SKIN_BOT_LINK,
                               skinbot_display=SKIN_BOT_DISPLAY)
    except Exception as e:
        app.logger.error(f"Dashboard error: {str(e)}")
        app.logger.error(f"Error type: {type(e).__name__}")
        app.logger.error(f"Traceback: {traceback.format_exc()}")

        # Render the error directly instead of redirecting (avoids redirect loops)
        return render_template('error.html',
                               message=f"Помилка завантаження панелі скінів: {str(e)}"), 500


@app.route('/skinbot/delete', methods=['POST'])
@skinbot_required
def skinbot_delete_skin():
    """Delete one of the current user's skins (record and file)."""
    try:
        data = request.get_json() or {}
        filename = data.get('filename')

        if not filename:
            return jsonify({'success': False, 'message': 'Не вказано файл'})

        error = delete_user_skin(session.get('skinbot_user_id'), filename)
        if error:
            return jsonify({'success': False, 'message': error})
        return jsonify({'success': True})
    except Exception as e:
        app.logger.error(f"Delete skin error: {str(e)}")
        return jsonify({'success': False, 'message': 'Помилка видалення'})

@app.route('/skinbot/telegram')
def skinbot_telegram():
    """Telegram dashboard page for SkinBot."""
    return render_template('skinbot_telegram.html',
                           skinbot_link=SKIN_BOT_LINK,
                           skinbot_display=SKIN_BOT_DISPLAY)


@app.route('/skinbot/telegram/api/skins')
@telegram_auth_required
def telegram_skins():
    """Return the current user's skins as JSON."""
    user = g.tg_user
    users = load_json(USERS_DB)
    skins = users.get(str(user['id']), {}).get('skins', [])
    skins = sorted(skins, key=lambda s: s.get('timestamp', 0), reverse=True)

    name = ' '.join(part for part in (user.get('first_name'), user.get('last_name')) if part)

    def sync_name(users):
        record = users.get(str(user['id']))
        if record is not None and record.get('name') != name:
            record['name'] = name

    update_json(USERS_DB, sync_name)

    return jsonify({
        'success': True,
        'user': {
            'first_name': user.get('first_name', ''),
            'last_name': user.get('last_name', ''),
            'username': user.get('username', ''),
            'photo_url': user.get('photo_url', ''),
        },
        'skins': [item for item in (serialize_skin(s) for s in skins) if item],
    })


@app.route('/skinbot/telegram/api/upload', methods=['POST'])
@telegram_auth_required
def telegram_upload_skin():
    """Upload a skin in Telegram SkinBot page"""
    upload = request.files.get('file')
    if not upload:
        return jsonify({'success': False, 'message': 'Файл не вибрано'}), 400

    raw = upload.read(SKIN_UPLOAD_MAX_BYTES + 1)
    if len(raw) > SKIN_UPLOAD_MAX_BYTES:
        return jsonify({'success': False, 'message': 'Файл завеликий (макс. 2 МБ)'}), 400

    try:
        processed = process_skin_image(raw)
    except ValueError as e:
        return jsonify({'success': False, 'message': str(e)}), 400
    except Exception:
        return jsonify({'success': False, 'message': 'Файл не є коректним PNG'}), 400

    user = g.tg_user
    user_id = user['id']
    filename = get_unique_filename(
        app.config['SKINS_FOLDER'],
        f"skin_{user_id}_{int(time.time())}.png"
    )

    with open(os.path.join(app.config['SKINS_FOLDER'], filename), 'wb') as f:
        f.write(processed)

    skin = {
        'filename': filename,
        'link': get_site_url() + url_for('download_skin', filename=filename),
        'upload_date': time.strftime('%Y-%m-%d %H:%M:%S'),
        'timestamp': time.time()
    }

    def add(users):
        record = users.setdefault(str(user_id), {
            'telegram_id': user_id,
            'username': user.get('username') or 'Unknown',
            'skins': []
        })
        record.setdefault('skins', []).append(skin)

    update_json(USERS_DB, add)
    return jsonify({'success': True, 'skin': serialize_skin(skin)})


@app.route('/skinbot/telegram/api/delete', methods=['POST'])
@telegram_auth_required
def telegram_delete_skin():
    """Delete a skin in Telegram SkinBot page"""
    data = request.get_json(silent=True) or {}
    filename = data.get('filename')
    if not filename:
        return jsonify({'success': False, 'message': 'Не вказано файл'}), 400

    error = delete_user_skin(g.tg_user['id'], filename)
    if error:
        return jsonify({'success': False, 'message': error}), 404
    return jsonify({'success': True})

@app.route('/skinbot/logout')
def skinbot_logout():
    """Log the SkinBot user out."""
    session.pop('skinbot_user_id', None)
    session.pop('skinbot_username', None)
    flash('Ви вийшли з SkinBot', 'info')
    return redirect(url_for('index'))

# ENTRY POINT

if __name__ == '__main__':
    try:
        logging.info("Запуск Flask сервера...")
        app.run(host='0.0.0.0', port=5000, debug=True)
    except Exception as e:
        logging.critical(f"Критична помилка: {str(e)}")

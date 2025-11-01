"""
Realtime chat server for ChatPal using Flask and Flask-SocketIO.

This module boots a Flask app, wires up Socket.IO event handlers for
connecting, joining, messaging, typing indicators, and disconnecting,
and serves the main HTML template.
"""

from flask import Flask, render_template, request, redirect, url_for, session, g
from flask_socketio import SocketIO, emit, join_room, leave_room
import json
from datetime import datetime
import sqlite3
import os
from werkzeug.security import generate_password_hash, check_password_hash

# Create the Flask application and initialize Socket.IO
app = Flask(__name__)
app.config['SECRET_KEY'] = 'your-secret-key-here'  # used by Flask/Socket.IO for session security
app.config['DATABASE'] = os.path.join(os.path.dirname(__file__), 'chatpal.db')
socketio = SocketIO(app, cors_allowed_origins="*")  # allow cross-origin Socket.IO connections

# In-memory state for tracking connected users
# - connected_users maps a Socket.IO session id (request.sid) to a username
# - user_count tracks the number of currently connected clients
connected_users = {}
user_count = 0


# ---------------------------
# Database helpers
# ---------------------------

def get_db():
    db = getattr(g, '_db', None)
    if db is None:
        db = sqlite3.connect(app.config['DATABASE'])
        db.row_factory = sqlite3.Row
        g._db = db
    return db


@app.teardown_appcontext
def close_db(exception):
    db = getattr(g, '_db', None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(app.config['DATABASE'])
    c = db.cursor()
    # users table
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            is_admin INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    # messages table
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            message TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            room_id INTEGER NOT NULL DEFAULT 1
        );
        """
    )

    # rooms table
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS rooms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL
        );
        """
    )

    # room_admins table
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS room_admins (
            room_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            PRIMARY KEY (room_id, username)
        );
        """
    )

    # memberships table
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS memberships (
            room_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            PRIMARY KEY (room_id, username)
        );
        """
    )

    # ensure older installs have room_id column
    cols = [r[1] for r in c.execute('PRAGMA table_info(messages)').fetchall()]
    if 'room_id' not in cols:
        c.execute("ALTER TABLE messages ADD COLUMN room_id INTEGER NOT NULL DEFAULT 1")

    # seed default admin if not exists
    c.execute("SELECT id FROM users WHERE username = ?", ("admin",))
    if c.fetchone() is None:
        c.execute(
            "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, ?)",
            ("admin", generate_password_hash("admin"), 1),
        )
    # seed default room 'general'
    c.execute("SELECT id FROM rooms WHERE name = ?", ("general",))
    if c.fetchone() is None:
        c.execute("INSERT INTO rooms (name) VALUES (?)", ("general",))

    db.commit()
    db.close()


# Ensure DB exists at startup
init_db()

@app.route('/')
def index():
    """Serve the main chat UI, requires login."""
    if 'username' not in session:
        return redirect(url_for('login'))
    return render_template(
        'index.html',
        current_user=session['username'],
        is_admin=session.get('is_admin', False),
    )


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        db = get_db()
        cur = db.execute("SELECT * FROM users WHERE username = ?", (username,))
        row = cur.fetchone()
        if row and check_password_hash(row['password_hash'], password):
            session['username'] = row['username']
            session['is_admin'] = bool(row['is_admin'])
            return redirect(url_for('index'))
        return render_template('login.html', error='Invalid credentials')
    return render_template('login.html')


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        if not username or not password:
            return render_template('signup.html', error='Username and password required')
        try:
            db = get_db()
            db.execute(
                "INSERT INTO users (username, password_hash, is_admin) VALUES (?, ?, 0)",
                (username, generate_password_hash(password)),
            )
            db.commit()
        except sqlite3.IntegrityError:
            return render_template('signup.html', error='Username already exists')
        session['username'] = username
        session['is_admin'] = False
        return redirect(url_for('index'))
    return render_template('signup.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/admin')
def admin():
    if not session.get('is_admin'):
        return redirect(url_for('index'))
    db = get_db()
    messages = db.execute(
        "SELECT id, username, message, timestamp, room_id FROM messages ORDER BY id DESC"
    ).fetchall()
    users = db.execute(
        "SELECT id, username, is_admin FROM users ORDER BY username"
    ).fetchall()
    rooms = db.execute("SELECT id, name FROM rooms ORDER BY name").fetchall()
    room_admin_map = {}
    for r in rooms:
        admins = db.execute(
            "SELECT username FROM room_admins WHERE room_id = ? ORDER BY username",
            (r['id'],),
        ).fetchall()
        room_admin_map[r['id']] = [a['username'] for a in admins]
    return render_template('admin.html', messages=messages, users=users, rooms=rooms, room_admin_map=room_admin_map)


# ---------------------------
# Rooms API
# ---------------------------

def is_room_admin(username: str, room_id: int) -> bool:
    db = get_db()
    row = db.execute("SELECT 1 FROM room_admins WHERE room_id = ? AND username = ?", (room_id, username)).fetchone()
    return row is not None


@app.route('/api/rooms', methods=['GET'])
def api_list_rooms():
    if 'username' not in session:
        return { 'error': 'unauthorized' }, 401
    db = get_db()
    rooms = db.execute("SELECT id, name FROM rooms ORDER BY name").fetchall()
    user = session['username']
    memberships = db.execute("SELECT room_id FROM memberships WHERE username = ?", (user,)).fetchall()
    joined_ids = {m['room_id'] for m in memberships}
    return {'rooms': [{'id': r['id'], 'name': r['name'], 'joined': r['id'] in joined_ids} for r in rooms]}


@app.route('/api/rooms', methods=['POST'])
def api_create_room():
    if not session.get('is_admin'):
        return { 'error': 'forbidden' }, 403
    name = (request.json or {}).get('name', '').strip()
    if not name:
        return { 'error': 'name required' }, 400
    try:
        db = get_db()
        cur = db.execute("INSERT INTO rooms (name) VALUES (?)", (name,))
        db.commit()
        return { 'id': cur.lastrowid, 'name': name }, 201
    except sqlite3.IntegrityError:
        return { 'error': 'room name exists' }, 409


@app.route('/api/rooms/<int:room_id>', methods=['PATCH'])
def api_rename_room(room_id: int):
    if 'username' not in session:
        return { 'error': 'unauthorized' }, 401
    name = (request.json or {}).get('name', '').strip()
    if not name:
        return { 'error': 'name required' }, 400
    if not (session.get('is_admin') or is_room_admin(session['username'], room_id)):
        return { 'error': 'forbidden' }, 403
    try:
        db = get_db()
        db.execute("UPDATE rooms SET name = ? WHERE id = ?", (name, room_id))
        db.commit()
        return { 'ok': True }
    except sqlite3.IntegrityError:
        return { 'error': 'room name exists' }, 409


@app.route('/api/rooms/<int:room_id>', methods=['DELETE'])
def api_delete_room(room_id: int):
    if 'username' not in session:
        return { 'error': 'unauthorized' }, 401
    if not (session.get('is_admin') or is_room_admin(session['username'], room_id)):
        return { 'error': 'forbidden' }, 403
    db = get_db()
    db.execute("DELETE FROM room_admins WHERE room_id = ?", (room_id,))
    db.execute("DELETE FROM memberships WHERE room_id = ?", (room_id,))
    db.execute("DELETE FROM messages WHERE room_id = ?", (room_id,))
    db.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
    db.commit()
    return { 'ok': True }


@app.route('/api/rooms/<int:room_id>/admins', methods=['POST', 'DELETE'])
def api_room_admins(room_id: int):
    if not session.get('is_admin'):
        return { 'error': 'forbidden' }, 403
    body = request.json or {}
    username = body.get('username', '').strip()
    if not username:
        return { 'error': 'username required' }, 400
    db = get_db()
    if request.method == 'POST':
        db.execute("INSERT OR IGNORE INTO room_admins (room_id, username) VALUES (?, ?)", (room_id, username))
    else:
        db.execute("DELETE FROM room_admins WHERE room_id = ? AND username = ?", (room_id, username))
    db.commit()
    return { 'ok': True }


@app.route('/api/rooms/<int:room_id>/join', methods=['POST'])
def api_join_room(room_id: int):
    if 'username' not in session:
        return { 'error': 'unauthorized' }, 401
    db = get_db()
    db.execute("INSERT OR IGNORE INTO memberships (room_id, username) VALUES (?, ?)", (room_id, session['username']))
    db.commit()
    return { 'ok': True }


@app.route('/api/rooms/<int:room_id>/leave', methods=['POST'])
def api_leave_room(room_id: int):
    if 'username' not in session:
        return { 'error': 'unauthorized' }, 401
    db = get_db()
    db.execute("DELETE FROM memberships WHERE room_id = ? AND username = ?", (room_id, session['username']))
    db.commit()
    return { 'ok': True }


@app.route('/api/rooms/<int:room_id>/messages', methods=['GET'])
def api_room_messages(room_id: int):
    if 'username' not in session:
        return { 'error': 'unauthorized' }, 401
    db = get_db()
    msgs = db.execute(
        "SELECT username, message, timestamp FROM messages WHERE room_id = ? ORDER BY id ASC",
        (room_id,),
    ).fetchall()
    return {'messages': [{'username': m['username'], 'message': m['message'], 'timestamp': m['timestamp']} for m in msgs]}

@socketio.on('connect')
def handle_connect():
    """Fired when a client establishes a Socket.IO connection."""
    global user_count
    user_count += 1
    print(f'User connected. Total users: {user_count}')

@socketio.on('disconnect')
def handle_disconnect():
    """Fired when a client disconnects; cleanup and notify others."""
    global user_count
    user_count -= 1
    username = connected_users.get(request.sid)
    if username:
        # Remove the user from the in-memory map and announce departure
        del connected_users[request.sid]
        emit('user_left', {'username': username, 'user_count': user_count}, broadcast=True)
    print(f'User disconnected. Total users: {user_count}')

@socketio.on('join')
def handle_join(data):
    """Register a user's name and optionally add them to a specific room."""
    username = data['username']
    room_id = data.get('room_id')
    # Associate this socket connection with the provided username
    connected_users[request.sid] = username

    # Join a lobby room for global notices
    join_room('room:general')

    if room_id:
        join_room(f'room:{room_id}')
        emit('user_joined', {
            'username': username,
            'user_count': user_count,
            'message': f'{username} joined room {room_id}'
        }, room=f'room:{room_id}', include_self=False)

    # Send initial state to the newly joined user
    emit('user_count_update', {'user_count': user_count})

@socketio.on('send_message')
def handle_message(data):
    """Receive a client's message and broadcast it to the room."""
    username = connected_users.get(request.sid, 'Anonymous')
    room_id = data.get('room_id') or 1
    message_data = {
        'username': username,
        'message': data['message'],
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }
    
    # Broadcast to specific room
    emit('receive_message', message_data, room=f'room:{room_id}')

    # Persist the message
    try:
        db = get_db()
        db.execute(
            "INSERT INTO messages (username, message, timestamp, room_id) VALUES (?, ?, ?, ?)",
            (message_data['username'], message_data['message'], message_data['timestamp'], room_id),
        )
        db.commit()
    except Exception as e:
        # Log and continue; chat should not crash on DB error
        print(f"Failed to save message: {e}")


@socketio.on('switch_room')
def handle_switch_room(data):
    """Leave a previous room and join a new room."""
    prev_room_id = data.get('prev_room_id')
    room_id = data.get('room_id')
    if prev_room_id:
        leave_room(f'room:{prev_room_id}')
    if room_id:
        join_room(f'room:{room_id}')

@socketio.on('typing')
def handle_typing(data):
    """Relay typing indicator state to other users (but not the sender)."""
    username = connected_users.get(request.sid, 'Anonymous')
    emit('user_typing', {
        'username': username,
        'is_typing': data['is_typing']
    }, room='general', include_self=False)

if __name__ == '__main__':
    # Start the development server with Socket.IO support
    socketio.run(app, debug=True, host='0.0.0.0', port=5000)

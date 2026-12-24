"""One SQLite writer, owned by the web application's event loop."""

import json
import sqlite3
from pathlib import Path

from .models import now_cn


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            '''
            PRAGMA journal_mode=WAL;
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS admin(id INTEGER PRIMARY KEY CHECK(id=1), password TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
                level TEXT NOT NULL, task TEXT NOT NULL, message TEXT NOT NULL);
        '''
        )
        self.tasks = {
            row['id']: json.loads(row['payload']) for row in self.db.execute('SELECT * FROM tasks')
        }

    def password(self):
        row = self.db.execute('SELECT password FROM admin WHERE id=1').fetchone()
        return row[0] if row else None

    def set_password(self, value):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO admin VALUES (1, ?)', (value,))

    def save(self, task):
        with self.db:
            self.db.execute(
                'INSERT OR REPLACE INTO tasks VALUES (?, ?)',
                (task['id'], json.dumps(task, ensure_ascii=False)),
            )
        self.tasks[task['id']] = task

    def delete(self, task_id):
        with self.db:
            self.db.execute('DELETE FROM tasks WHERE id=?', (task_id,))
        self.tasks.pop(task_id)

    def log(self, message, task=None, level='info'):
        tag = f"{task['owner']} · {task['id'][:6]}" if task else '系统'
        with self.db:
            row = self.db.execute(
                'INSERT INTO logs(at,level,task,message) VALUES (?,?,?,?)',
                (now_cn().isoformat(' '), level, tag, message),
            )
            if row.lastrowid % 100 == 0:
                self.db.execute('DELETE FROM logs WHERE id<=?', (row.lastrowid - 5000,))

    def logs(self):
        return [dict(row) for row in self.db.execute('SELECT * FROM logs ORDER BY id DESC LIMIT 150')]

    def close(self):
        self.db.close()

# layers/auth.py
import sqlite3, time, jwt
from dataclasses import dataclass
from pwdlib import PasswordHash

hasher = PasswordHash.recommended()


class AuthError(Exception):
    pass


@dataclass
class Principal:
    user_id: str
    role: str


class Auth:
    def __init__(self, secret: str, minutes: int = 60, db_path: str = "users.db"):
        self.secret = secret
        self.minutes = minutes
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS users ("
            "username TEXT PRIMARY KEY, password_hash TEXT, role TEXT DEFAULT 'user')"
        )
        self.db.commit()

    def register(self, username: str, password: str):
        try:
            self.db.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, hasher.hash(password)),
            )
            self.db.commit()
        except sqlite3.IntegrityError:
            raise AuthError("Username already taken")

    def login(self, username: str, password: str) -> str:
        row = self.db.execute(
            "SELECT password_hash, role FROM users WHERE username = ?", (username,)
        ).fetchone()
        if row is None or not hasher.verify(password, row[0]):
            raise AuthError("Wrong username or password")   # dono case mein same message
        payload = {"sub": username, "role": row[1], "exp": time.time() + self.minutes * 60}
        return jwt.encode(payload, self.secret, algorithm="HS256")

    def verify(self, token: str) -> Principal:
        try:
            data = jwt.decode(token, self.secret, algorithms=["HS256"])
        except jwt.PyJWTError:
            raise AuthError("Invalid or expired token")
        return Principal(data["sub"], data["role"])

    def close(self):
        self.db.close()
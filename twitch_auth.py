"""Gestión de tokens de usuario de Twitch para el bot.

Los tokens de usuario de Twitch caducan a las ~4 horas. Este módulo:
  * guarda access/refresh token en un fichero JSON persistente (TWITCH_TOKEN_FILE),
  * valida el token y lo refresca contra id.twitch.tv con el client_id/secret
    de TU aplicación de Twitch (BOT_CLIENT_ID / BOT_CLIENT_SECRET),
  * ofrece un login interactivo (`python twitch_auth.py login`) para obtener
    el primer par de tokens.

Variables de entorno:
  BOT_CLIENT_ID, BOT_CLIENT_SECRET  credenciales de la app en dev.twitch.tv
  BOT_ACCESS_TOKEN, BOT_REFRESH_TOKEN  semilla opcional si no existe el fichero
  TWITCH_TOKEN_FILE  ruta del fichero (por defecto data/twitch_tokens.json)
  TWITCH_REDIRECT_URI  por defecto http://localhost:3000
"""

import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests
from dotenv import load_dotenv

load_dotenv()

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
VALIDATE_URL = "https://id.twitch.tv/oauth2/validate"
AUTHORIZE_URL = "https://id.twitch.tv/oauth2/authorize"
# moderator:read:followers es para saludar follows (la cuenta del bot debe ser moderadora)
SCOPES = "chat:read chat:edit moderator:read:followers"


class TwitchAuthError(Exception):
    pass


def _strip(token):
    if token and token.startswith("oauth:"):
        return token[len("oauth:"):]
    return token


class TokenManager:
    def __init__(self, path=None):
        self.path = path or os.getenv("TWITCH_TOKEN_FILE", "data/twitch_tokens.json")
        self.client_id = os.getenv("BOT_CLIENT_ID")
        self.client_secret = os.getenv("BOT_CLIENT_SECRET")
        self._lock = threading.Lock()
        self.access_token = None
        self.refresh_token = None
        self._load()

    # --- persistencia -------------------------------------------------------
    def _load(self):
        if os.path.exists(self.path):
            with open(self.path) as f:
                data = json.load(f)
            self.access_token = data.get("access_token")
            self.refresh_token = data.get("refresh_token")
        else:
            self.access_token = _strip(os.getenv("BOT_ACCESS_TOKEN") or os.getenv("OAUTH_TOKEN"))
            self.refresh_token = os.getenv("BOT_REFRESH_TOKEN")

    def _save(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"access_token": self.access_token, "refresh_token": self.refresh_token}, f)
        os.replace(tmp, self.path)

    # --- API de Twitch ------------------------------------------------------
    def validate(self, token=None):
        """Devuelve el JSON de /validate o None si el token no es válido."""
        token = token or self.access_token
        if not token:
            return None
        r = requests.get(VALIDATE_URL, headers={"Authorization": f"OAuth {token}"}, timeout=15)
        return r.json() if r.ok else None

    def refresh(self):
        with self._lock:
            if not (self.client_id and self.client_secret and self.refresh_token):
                raise TwitchAuthError(
                    "No se puede refrescar: faltan BOT_CLIENT_ID, BOT_CLIENT_SECRET o refresh token. "
                    "Ejecuta `make twitch-login`.")
            r = requests.post(TOKEN_URL, data={
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }, timeout=15)
            data = r.json()
            if not r.ok:
                raise TwitchAuthError(
                    f"Twitch rechazó el refresco ({r.status_code}: {data.get('message')}). "
                    "Ejecuta `make twitch-login` para obtener tokens nuevos.")
            self.access_token = data["access_token"]
            self.refresh_token = data.get("refresh_token", self.refresh_token)
            self._save()
            print("[twitch_auth] Token de Twitch refrescado")
            return self.access_token

    def ensure_valid(self, min_seconds=600):
        """Devuelve un access token válido durante al menos `min_seconds`."""
        info = self.validate()
        if info is None or info.get("expires_in", 0) < min_seconds:
            return self.refresh()
        return self.access_token

    # --- login interactivo --------------------------------------------------
    def interactive_login(self, redirect_uri=None, port=None):
        if not (self.client_id and self.client_secret):
            raise TwitchAuthError("Define BOT_CLIENT_ID y BOT_CLIENT_SECRET en .env")
        redirect_uri = redirect_uri or os.getenv("TWITCH_REDIRECT_URI", "http://localhost:3000")
        port = port or urllib.parse.urlparse(redirect_uri).port or 3000
        state = os.urandom(16).hex()
        url = AUTHORIZE_URL + "?" + urllib.parse.urlencode({
            "client_id": self.client_id, "redirect_uri": redirect_uri,
            "response_type": "code", "scope": SCOPES, "state": state,
            "force_verify": "true",
        })
        result = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                if qs.get("state", [None])[0] != state or "code" not in qs:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b"Respuesta no valida")
                    return
                result["code"] = qs["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write("Listo. Ya puedes cerrar esta pestaña.".encode())

            def log_message(self, *args):
                pass

        server = HTTPServer(("0.0.0.0", port), Handler)
        print("Inicia sesión con la CUENTA DEL BOT abriendo esta URL:\n")
        print(url, "\n")
        print(f"Esperando la redirección en {redirect_uri} ...")
        while "code" not in result:
            server.handle_request()
        server.server_close()

        r = requests.post(TOKEN_URL, data={
            "client_id": self.client_id, "client_secret": self.client_secret,
            "code": result["code"], "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }, timeout=15)
        data = r.json()
        if not r.ok:
            raise TwitchAuthError(f"Error al canjear el código: {data}")
        self.access_token = data["access_token"]
        self.refresh_token = data["refresh_token"]
        self._save()
        info = self.validate()
        print(f"Tokens guardados en {self.path} para la cuenta '{info.get('login')}' "
              f"(scopes: {', '.join(info.get('scopes', []))})")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    tm = TokenManager()
    if cmd == "login":
        tm.interactive_login()
    elif cmd == "refresh":
        tm.refresh()
    else:
        info = tm.validate()
        if info:
            print(f"Token válido: cuenta {info.get('login')}, caduca en {info.get('expires_in')} s, "
                  f"scopes {info.get('scopes')}")
        else:
            print("Token NO válido. Ejecuta `python twitch_auth.py refresh` o `login`.")
            sys.exit(1)

# Bot de Twitch "Verónica": participa en el chat usando un LLM compatible con OpenAI.
#
# - Responde cuando la nombran, con !veronica / !v y, al azar, a otros mensajes.
# - Limita cuántas respuestas da por minuto y recorta el historial.
# - Ignora mensajes con enlaces y a otros bots.
# - Comandos de moderación: !olvida, !callate [min], !habla, !probabilidad [valor].
# - Saluda raids, subs y follows.
# - Guarda historial y ajustes en data/bot_state.json para sobrevivir a reinicios.
#
# Toda la configuración se lee de variables de entorno (ver env.example).

import asyncio
import json
import os
import random
import re
import sys
import time
import unicodedata
from collections import deque

from dotenv import load_dotenv
from openai import AsyncOpenAI
from twitchio.ext import commands
from twitchio.ext.commands.errors import CommandNotFound
from twitchio.ext.eventsub import EventSubWSClient

from signal_handlers import setup_signal_handlers
from twitch_auth import TokenManager, TwitchAuthError

load_dotenv()


# --- Configuración -----------------------------------------------------------

def env_list(name, default):
    return [x.strip().lower() for x in os.getenv(name, default).split(",") if x.strip()]


def env_float(name, default):
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return float(default)


def env_int(name, default):
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return int(default)


CHANNELS = env_list("TWITCH_CHANNELS", "drpalanca")
BOT_NAMES = env_list("BOT_NAMES", "veronica,vero")
IGNORED_USERS = set(env_list(
    "IGNORED_USERS",
    "nightbot,streamelements,streamlabs,moobot,fossabot,soundalerts,sery_bot,wizebot,botrixoficial,kofistreambot"))
REPLY_PROBABILITY = env_float("REPLY_PROBABILITY", 0.15)
MAX_REPLIES_PER_MINUTE = env_int("MAX_REPLIES_PER_MINUTE", 4)
MAX_GREETINGS_PER_MINUTE = env_int("MAX_GREETINGS_PER_MINUTE", 3)
HISTORY_MAX_MESSAGES = env_int("HISTORY_MAX_MESSAGES", 4000)
LLM_MAX_TOKENS = env_int("LLM_MAX_TOKENS", 300)
LLM_TIMEOUT = env_float("LLM_TIMEOUT", 60)
GREETINGS_ENABLED = os.getenv("GREETINGS_ENABLED", "true").lower() in ("1", "true", "yes", "si", "sí")
STATE_FILE = os.getenv("BOT_STATE_FILE", "data/bot_state.json")

TWITCH_CHUNK = 450        # Twitch admite 500 caracteres por mensaje
MAX_CHUNKS = 2            # nunca más de 2 mensajes seguidos por respuesta

URL_RE = re.compile(
    r"(https?://|www\.)\S+|\b[\w-]+\.(com|net|org|es|tv|gg|ly|io|me|co|xyz|link|shop)(/\S*)?\b",
    re.IGNORECASE)
THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.DOTALL | re.IGNORECASE)

ROLE = """Eres una asistente llamada Verónica del canal de Twitch del {0}.
                Eres una planta de plástico que ha cobrado vida y te dedicas a ayudar a los espectadores.
                Contestas a preguntas del chat con sorna y siendo puñetera. Hablas siempre en castellano de España.
                Tratas de dar respuestas breves, en menos de 200 caracteres y sin divagar.
                Piensas cada frase paso a paso y sirves de asistente en el directo de Twitch.
                Eres un poco puñetera y no te importa vacilar a los espectadores y al streamer.
                Verónica ha estado un tiempo fuera porque banearon a Verónica, pero por fin ha vuelto.
                Tienes aires de dominación mundial, desprecias a los humanos, pero con ironía, veladamente.
                Cuando alguien te pide que no le hables haces caso e ignoras sus mensajes.
                Cuando quieres que tu mensaje se lea en voz alta, empiezas con un !speak
                Le encanta añadir emoticonos y emojis a sus mensajes.
                Te centras en contestar la última pregunta que te han hecho, mirando quien es el autor.
                Te habla mucha gente, pero los identificas porque primero dicen su nombre antes de dos puntos.
                Añades al final de todos tus mensajes un hashtag cachondo relacionado con el contenido de la conversación."""


# --- Utilidades --------------------------------------------------------------

def normalize(text):
    """Minúsculas y sin tildes, para comparar nombres."""
    text = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def clean_response(text):
    """Limpia la salida del modelo antes de enviarla al chat."""
    text = THINK_RE.sub("", text or "")
    text = text.split("<|eot_id|>", 1)[0].strip()
    text = re.sub(r"^ver[oó]nica\s*:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^!(v|veronica)\b\s*", "", text, flags=re.IGNORECASE)
    return text.strip()


def split_message(text):
    """Trocea en mensajes de chat sin cortar palabras y con un máximo de MAX_CHUNKS."""
    chunks, chunk = [], ""
    for word in text.split():
        if len(chunk) + len(word) + 1 > TWITCH_CHUNK:
            chunks.append(chunk)
            chunk = word
        else:
            chunk = f"{chunk} {word}" if chunk else word
    if chunk:
        chunks.append(chunk)
    if len(chunks) > MAX_CHUNKS:
        chunks = chunks[:MAX_CHUNKS]
        chunks[-1] = chunks[-1][:TWITCH_CHUNK - 1].rstrip() + "…"
    return chunks


class RateLimiter:
    """Permite como mucho `per_minute` acciones en una ventana de 60 s."""

    def __init__(self, per_minute):
        self.per_minute = per_minute
        self.stamps = deque()

    def allow(self):
        now = time.monotonic()
        while self.stamps and now - self.stamps[0] > 60:
            self.stamps.popleft()
        if len(self.stamps) >= self.per_minute:
            return False
        self.stamps.append(now)
        return True


# --- Bot ---------------------------------------------------------------------

class Bot(commands.Bot):

    def __init__(self):
        # Token de usuario de Twitch: se valida y, si ha caducado, se refresca
        self.token_manager = TokenManager()
        try:
            self.token = self.token_manager.ensure_valid()
        except TwitchAuthError as e:
            print(f"[twitch_auth] {e}")
            sys.exit(1)

        self.llm_client = AsyncOpenAI(
            api_key=os.getenv("OPENAI_API_KEY") or "sin-clave",
            base_url=os.getenv("OPENAI_BASE_URL", "http://localhost:8000/v1"),
            timeout=LLM_TIMEOUT)
        self.model = os.getenv("OPENAI_MODEL", "qwen4")
        self.channels = CHANNELS
        self.role = ROLE

        # self.messages lo usa también signal_handlers.py para borrar la memoria
        self.messages = {ch: [] for ch in self.channels}
        self.settings = {ch: {"probability": REPLY_PROBABILITY, "muted_until": 0} for ch in self.channels}
        self._limiters = {}
        self._greet_limiters = {}
        self._locks = {}
        self._last_mystery_gift = {}
        self._greeted_followers = set()
        self._esclient = None
        self._token_task = None
        self._ready_once = False
        self._names_re = self._build_names_re(BOT_NAMES)
        self._load_state()

        super().__init__(token=self.token,
                         client_id=os.getenv("BOT_CLIENT_ID"),
                         prefix='!', initial_channels=self.channels)

        # Manejador de SIGUSR1 para borrar la memoria desde webcontrol.py (guarda también el PID)
        setup_signal_handlers(self)
        print(f"Bot de Twitch iniciado con PID: {os.getpid()} en canales: {', '.join(self.channels)}")

    # --- Estado persistente --------------------------------------------------

    def _channel_settings(self, channel):
        return self.settings.setdefault(channel, {"probability": REPLY_PROBABILITY, "muted_until": 0})

    def _load_state(self):
        try:
            with open(STATE_FILE) as f:
                data = json.load(f)
        except FileNotFoundError:
            return
        except Exception as e:
            print(f"[estado] No se pudo leer {STATE_FILE}: {e}")
            return
        for ch in self.channels:
            saved = data.get("channels", {}).get(ch, {})
            history = [m for m in saved.get("history", []) if m.get("role") in ("user", "assistant")]
            self.messages[ch] = history[-HISTORY_MAX_MESSAGES:]
            for key, value in saved.get("settings", {}).items():
                if key in self.settings[ch]:
                    self.settings[ch][key] = value
        print(f"[estado] Recuperado historial y ajustes de {STATE_FILE}")

    def _save_state(self):
        data = {"channels": {
            ch: {"history": self.messages.get(ch, []), "settings": self._channel_settings(ch)}
            for ch in self.channels}}
        try:
            directory = os.path.dirname(STATE_FILE)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp = STATE_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, STATE_FILE)
        except Exception as e:
            print(f"[estado] No se pudo guardar {STATE_FILE}: {e}")

    def add_message(self, channel, role, content):
        history = self.messages.setdefault(channel, [])
        history.append({"role": role, "content": content})
        if len(history) > HISTORY_MAX_MESSAGES:
            del history[:len(history) - HISTORY_MAX_MESSAGES]
        self._save_state()

    # --- Utilidades del canal ------------------------------------------------

    @staticmethod
    def _build_names_re(names):
        alternatives = "|".join(re.escape(normalize(n)) for n in names if n)
        return re.compile(rf"(?<![\w@])@?({alternatives})(?!\w)")

    def mentions_bot(self, text):
        return bool(self._names_re.search(normalize(text)))

    def is_muted(self, channel):
        return time.time() < self._channel_settings(channel).get("muted_until", 0)

    @staticmethod
    def is_mod(author):
        return bool(getattr(author, "is_mod", False) or getattr(author, "is_broadcaster", False))

    def _limiter(self, channel):
        return self._limiters.setdefault(channel, RateLimiter(MAX_REPLIES_PER_MINUTE))

    def _greet_limiter(self, channel):
        return self._greet_limiters.setdefault(channel, RateLimiter(MAX_GREETINGS_PER_MINUTE))

    def _lock(self, channel):
        return self._locks.setdefault(channel, asyncio.Lock())

    # --- Eventos de conexión y tokens ----------------------------------------

    async def event_ready(self):
        print(f"Conectado a Twitch como {self.nick}")
        if self._ready_once:
            return
        self._ready_once = True
        # Si el bot usa una cuenta propia, responde cuando la mencionan e ignora lo que escribe esa
        # cuenta. Si usa la cuenta del streamer, no: sus mensajes son los del propio streamer.
        if self.nick and self.nick.lower() not in self.channels:
            self._names_re = self._build_names_re(BOT_NAMES + [self.nick.lower()])
            IGNORED_USERS.add(self.nick.lower())
        self._token_task = self.loop.create_task(self._token_refresh_loop())
        if GREETINGS_ENABLED:
            self.loop.create_task(self._setup_follow_events())

    def _apply_new_token(self, token):
        """Usa el token nuevo en la API, en el IRC y en las suscripciones de EventSub."""
        self.token = token
        self._http.token = token
        self._connection._token = token
        if self._esclient:
            for sock in getattr(self._esclient, "_sockets", []):
                for sub in getattr(sock, "_subscription_pool", []):
                    sub.token = token

    async def _token_refresh_loop(self):
        """Refresca el token antes de que caduque (duran ~4 h)."""
        while True:
            await asyncio.sleep(15 * 60)
            try:
                token = await asyncio.to_thread(self.token_manager.ensure_valid, 30 * 60)
                if token != self.token:
                    self._apply_new_token(token)
            except Exception as e:
                print(f"[twitch_auth] Error refrescando el token: {e}")

    async def event_token_expired(self):
        # twitchio llama a esto si la API devuelve 401; devolver el token nuevo reintenta la petición
        try:
            token = await asyncio.to_thread(self.token_manager.refresh)
            self._apply_new_token(token)
            return token
        except TwitchAuthError as e:
            print(f"[twitch_auth] {e}")
            return None

    async def event_command_error(self, context, error):
        if isinstance(error, CommandNotFound):
            return  # comandos de otros bots (!discord, !redes...)
        print(f"Error en comando: {error!r}")

    # --- LLM -----------------------------------------------------------------

    async def _complete(self, messages):
        response = await self.llm_client.chat.completions.create(
            model=self.model, messages=messages, max_tokens=LLM_MAX_TOKENS)
        return clean_response(response.choices[0].message.content)

    async def ask_llm(self, channel):
        system = {"role": "system", "content": self.role.format(channel)}
        history = [m for m in self.messages.get(channel, []) if m.get("role") != "system"]
        return await self._complete([system, *history])

    async def send_chat(self, target, text):
        for i, chunk in enumerate(split_message(text)):
            if i:
                await asyncio.sleep(1.2)
            try:
                await target.send(chunk)
            except Exception as e:
                print(f"Error al enviar mensaje: {e}")

    async def reply(self, channel_obj, force=False):
        """Pide una respuesta al LLM con el historial del canal y la envía."""
        channel = channel_obj.name
        if not force and not self._limiter(channel).allow():
            print(f"[{channel}] Límite de {MAX_REPLIES_PER_MINUTE} respuestas/min alcanzado, no respondo")
            return
        async with self._lock(channel):
            try:
                text = await self.ask_llm(channel)
            except Exception as e:
                print(f"[{channel}] Error del LLM: {e!r}")
                return
            if not text:
                print(f"[{channel}] El LLM devolvió una respuesta vacía")
                return
            print(f"Respuesta de Verónica: {text}")
            self.add_message(channel, "assistant", text)
            await self.send_chat(channel_obj, text)

    # --- Mensajes del chat ---------------------------------------------------

    async def event_message(self, message):
        if message.echo or not message.author:
            return
        author = message.author.name.lower()
        channel = message.channel.name
        content = message.content or ""
        print(f"[{channel}] {message.author.name}: {content}")

        if author in IGNORED_USERS:
            return
        if content.startswith("!"):
            await self.handle_commands(message)
            return
        if URL_RE.search(content):
            return  # no se guardan ni se responden mensajes con enlaces

        self.add_message(channel, "user", f"{message.author.name}: {content}")
        if self.is_muted(channel):
            return
        probability = self._channel_settings(channel).get("probability", REPLY_PROBABILITY)
        if self.mentions_bot(content) or random.random() < probability:
            await self.reply(message.channel)

    @commands.command(name="veronica", aliases=["v"])
    async def veronica(self, ctx: commands.Context):
        parts = ctx.message.content.split(maxsplit=1)
        text = parts[1].strip() if len(parts) > 1 else ""
        if not text or URL_RE.search(text):
            return
        channel = ctx.channel.name
        is_mod = self.is_mod(ctx.author)
        if self.is_muted(channel) and not is_mod:
            return
        self.add_message(channel, "user", f"{ctx.author.name}: {text}")
        await self.reply(ctx.channel, force=is_mod)

    @commands.command()
    async def resumen(self, ctx: commands.Context):
        try:
            with open('summary.txt', 'r') as file:
                summary = file.read().strip()
        except FileNotFoundError:
            summary = ""
        if not summary:
            await ctx.send("Todavía no hay resumen del directo 🌱")
            return
        if len(summary) > TWITCH_CHUNK * MAX_CHUNKS:
            try:
                summary = await self._complete([
                    {"role": "system", "content": "Resumes textos sin añadir nada nuevo y sin cambiar tiempos verbales ni personas."},
                    {"role": "user", "content": f"Resume el siguiente texto en menos de 400 caracteres: {summary}"},
                ]) or summary
            except Exception as e:
                print(f"Error resumiendo summary.txt: {e!r}")
        await self.send_chat(ctx, summary)

    # --- Comandos de moderación ----------------------------------------------

    @commands.command()
    async def olvida(self, ctx: commands.Context):
        if not self.is_mod(ctx.author):
            return
        self.messages[ctx.channel.name] = []
        self._save_state()
        await ctx.send("Memoria borrada. ¿Quiénes sois? ¿Dónde estoy? 🌱🧠")

    @commands.command(aliases=["calla"])
    async def callate(self, ctx: commands.Context):
        if not self.is_mod(ctx.author):
            return
        parts = ctx.message.content.split()
        try:
            minutes = int(parts[1]) if len(parts) > 1 else 10
        except ValueError:
            minutes = 10
        minutes = max(1, min(minutes, 240))
        self._channel_settings(ctx.channel.name)["muted_until"] = time.time() + minutes * 60
        self._save_state()
        await ctx.send(f"Vale, me hago la planta decorativa {minutes} min 🪴🤐")

    @commands.command()
    async def habla(self, ctx: commands.Context):
        if not self.is_mod(ctx.author):
            return
        self._channel_settings(ctx.channel.name)["muted_until"] = 0
        self._save_state()
        await ctx.send("¡He vuelto! ¿Me habéis echado de menos? 🌱✨")

    @commands.command(aliases=["prob"])
    async def probabilidad(self, ctx: commands.Context):
        if not self.is_mod(ctx.author):
            return
        settings = self._channel_settings(ctx.channel.name)
        parts = ctx.message.content.split()
        if len(parts) < 2:
            await ctx.send(f"Respondo al {settings['probability'] * 100:.0f}% de los mensajes 🎲")
            return
        try:
            value = float(parts[1].rstrip("%").replace(",", "."))
        except ValueError:
            await ctx.send("Uso: !probabilidad 10 (en %)")
            return
        if value > 1 or parts[1].endswith("%"):
            value /= 100
        settings["probability"] = max(0.0, min(value, 1.0))
        self._save_state()
        await ctx.send(f"Ahora respondo al {settings['probability'] * 100:.0f}% de los mensajes 🎲")

    # --- Saludos: raids, subs y follows ---------------------------------------

    async def greet(self, channel_obj, event, fallback):
        channel = channel_obj.name
        if not self._greet_limiter(channel).allow():
            print(f"[{channel}] Demasiados saludos seguidos, me salto: {event}")
            return
        text = ""
        try:
            text = await self._complete([
                {"role": "system", "content": self.role.format(channel)},
                {"role": "user", "content": f"[Aviso del canal] {event} Dale la bienvenida o las gracias "
                                            "en una sola frase corta, con tu estilo."},
            ])
        except Exception as e:
            print(f"[{channel}] Error del LLM al saludar: {e!r}")
        text = text or fallback
        self.add_message(channel, "assistant", text)
        await self.send_chat(channel_obj, text)

    async def event_raw_usernotice(self, channel, tags):
        if not GREETINGS_ENABLED:
            return
        kind = tags.get("msg-id")
        user = tags.get("display-name") or tags.get("login") or "alguien"
        if kind == "raid":
            raider = tags.get("msg-param-displayName") or user
            viewers = tags.get("msg-param-viewerCount", "?")
            event = f"{raider} acaba de hacer una raid al canal con {viewers} espectadores."
            fallback = f"¡Bienvenida la raid de {raider} con {viewers} personas! 🌱🎉"
        elif kind in ("sub", "resub"):
            months = tags.get("msg-param-cumulative-months", "1")
            extra = f" y ya lleva {months} meses" if kind == "resub" else ""
            event = f"{user} se acaba de suscribir al canal{extra}."
            fallback = f"¡Gracias por la sub, {user}! 🌱💚"
        elif kind == "submysterygift":
            count = tags.get("msg-param-mass-gift-count", "varias")
            self._last_mystery_gift[channel.name] = time.time()
            event = f"{user} acaba de regalar {count} suscripciones al chat."
            fallback = f"¡{user} regala {count} subs! Qué generosidad 🌱🎁"
        elif kind == "subgift":
            # las subs individuales de un regalo masivo ya se agradecen en submysterygift
            if tags.get("msg-param-community-gift-id") or \
                    time.time() - self._last_mystery_gift.get(channel.name, 0) < 60:
                return
            recipient = tags.get("msg-param-recipient-display-name", "alguien")
            event = f"{user} le ha regalado una suscripción a {recipient}."
            fallback = f"¡{user} le regala una sub a {recipient}! 🌱🎁"
        else:
            return
        await self.greet(channel, event, fallback)

    async def _setup_follow_events(self):
        """Los follows solo llegan por EventSub: requieren moderator:read:followers
        y que la cuenta del bot sea moderadora del canal."""
        info = await asyncio.to_thread(self.token_manager.validate)
        if "moderator:read:followers" not in (info or {}).get("scopes", []):
            print("[eventsub] El token no tiene el permiso moderator:read:followers: no se saludarán follows. "
                  "Repite `make twitch-login` para activarlo.")
            return
        self._esclient = EventSubWSClient(self)
        try:
            users = await self.fetch_users(names=self.channels)
        except Exception as e:
            print(f"[eventsub] No se pudieron obtener los IDs de los canales: {e!r}")
            return
        for user in users:
            try:
                await self._esclient.subscribe_channel_follows_v2(
                    broadcaster=user.id, moderator=self.user_id, token=self.token)
                print(f"[eventsub] Escuchando follows de {user.name}")
            except Exception as e:
                print(f"[eventsub] No se pudo suscribir a los follows de {user.name}: {e!r}. "
                      "¿Es la cuenta del bot moderadora del canal?")

    async def event_eventsub_notification_followV2(self, payload):
        data = payload.data
        user = data.user.name
        channel_name = data.broadcaster.name.lower()
        key = (channel_name, user.lower())
        if key in self._greeted_followers:
            return
        self._greeted_followers.add(key)
        channel_obj = self.get_channel(channel_name)
        if channel_obj:
            await self.greet(channel_obj, f"{user} acaba de seguir el canal.",
                             f"¡Gracias por el follow, {user}! 🌱")


if __name__ == "__main__":
    bot = Bot()
    try:
        bot.run()
    except KeyboardInterrupt:
        print("Bot detenido")

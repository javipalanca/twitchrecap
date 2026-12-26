# TwitchRecap

TwitchRecap is a project that aims to provide a comprehensive recap of Twitch streams. It allows users to easily browse and search for past streams, view highlights, and get detailed information about streamers and their content.

## Installation

1. Clone the repository: `git clone https://github.com/your-username/twitchrecap.git`
2. Install the required dependencies: `pip install -r requirements.txt`
3. Set up your Twitch API credentials in the `.env` file
4. Start the recap: `python summarize.py`
5. Run the Twitch bot: `python bot.py`


## Bot de Twitch (Verónica)

Se arranca con `make up` (o `make restart`). Configuración en `.env` (ver `env.example`).

**Cuándo responde**
- Siempre que la nombran (`veronica`, `vero`, `@nick_del_bot`) o con `!veronica texto` / `!v texto`.
- Al azar al `REPLY_PROBABILITY` de los mensajes.
- Como mucho `MAX_REPLIES_PER_MINUTE` respuestas por minuto (los mods no cuentan).
- Nunca a mensajes con enlaces ni a los usuarios de `IGNORED_USERS`.

**Comandos para moderadores**
| Comando | Efecto |
|---|---|
| `!olvida` | Borra la memoria de la conversación |
| `!callate [min]` | No responde durante N minutos (10 por defecto) |
| `!habla` | Quita el silencio |
| `!probabilidad [n]` | Muestra o cambia el % de respuesta aleatoria |

**Saludos**: raids y subs llegan por el chat. Los follows necesitan que la cuenta del bot sea
moderadora del canal y el permiso `moderator:read:followers` (incluido en `make twitch-login`).

**Persistencia**: tokens en `data/twitch_tokens.json` e historial/ajustes en `data/bot_state.json`
(carpeta montada como volumen).

**Tokens**: el bot renueva solo el token de Twitch. Si alguna vez deja de valer, `make twitch-login`
(con `ssh -L 3000:localhost:3000` para abrir el login desde tu navegador).

**Caídas**: si un bot se cae se reinicia solo; `make status` muestra `unhealthy` si alguno sigue caído.

## Contributing

Contributions are welcome! If you would like to contribute to TwitchRecap, please follow these steps:

1. Fork the repository
2. Create a new branch: `git checkout -b feature/your-feature-name`
3. Make your changes and commit them: `git commit -m 'Add your feature'`
4. Push to the branch: `git push origin feature/your-feature-name`
5. Submit a pull request

## License

This project is licensed under the MIT License.

# Run StudyLoop on a server

On your own computer you need nothing from this page: [install StudyLoop](../get-started/index.md)
and set the rest in **Settings**. Run it on a server when participants connect from their
own computers, or when several people work on the same studies.

## Start it

```bash
git clone https://github.com/idreesshaikh/StudyLoop.git
cd StudyLoop
uv sync --package middleware --no-dev --frozen
npm --prefix platform ci && npm --prefix platform run build
cp .env.example .env.local
uv run --no-sync --env-file .env.local python -m middleware
```

The settings are environment variables, kept in `.env.local`, which Git ignores. Restart
the server after you change one.

## Who can open it

Without further settings, anybody who can reach the server can read and change every
study. Before others can reach it:

1. Set `MIDDLEWARE_AUTH=token` and `MIDDLEWARE_TOKEN` to a long random text. StudyLoop then
   asks for it as **Session token**. Everybody who has it can do everything.
2. Put it behind HTTPS, with a reverse proxy such as Caddy or nginx.
3. Back up the database and the data folder.

Participants don't get the token. Their [link](../platform/participants.md) connects
StudyCode to their own sessions. The
[security policy](https://github.com/idreesshaikh/StudyLoop/blob/main/SECURITY.md#access-and-capture)
says how to set up access and what is captured. Whether a server may hold your participants' data is
a question for your data protection officer.

## Settings

| Variable | Use |
| --- | --- |
| `MIDDLEWARE_HOST` | Address to listen on. The sample file uses `127.0.0.1`, this computer only; without the setting it is `0.0.0.0`, every network |
| `MIDDLEWARE_PORT` | Port (8000) |
| `MIDDLEWARE_DB` | The SQLite database (`.study-data/middleware.sqlite3`) |
| `DATABASE_URL` | A PostgreSQL database instead |
| `MIDDLEWARE_DATA_DIR` | Folder for uploaded files (`.study-data`) |
| `MIDDLEWARE_AUTH` | `none` (the default) or `token` |
| `MIDDLEWARE_TOKEN` | The token |
| `MIDDLEWARE_SETTINGS` | The file that the Settings page writes (`~/.config/studyloop/settings.json`). Empty: the page changes nothing, and only the variables count |
| `MIDDLEWARE_S2_API_KEY` | A Semantic Scholar key for the [literature library](literature-library.md) |
| `MIDDLEWARE_LITERATURE` | `0`: never ask Semantic Scholar. `1`: fill the library in any database. Not set: fill it in the server's own database |
| `MIDDLEWARE_PROTOCOL` | A protocol file, for a server that runs a single study not designed in the app |
| `MIDDLEWARE_WEB` | The built web app (`platform/dist`) |
| `MIDDLEWARE_API_ONLY` | `1`: run without the web app |

The variables for the language model are under
[Connect a model](model-providers.md#on-a-server). With a token, or opened from another
computer, the Settings page shows the model but can't change it.

## Commands

`uv run --no-sync --env-file .env.local python -m middleware <command>`:

| Command | What it does |
| --- | --- |
| `serve` | Run the server (the default) |
| `literature` | Bring the [literature library](literature-library.md) up to date now |
| `templates` | Check the templates and list them |
| `seed-example` | Add the example study with simulated sessions; safe to repeat |

## Next steps

- [Connect a model](model-providers.md)
- [Give participants StudyCode](../platform/give-participants-studycode.md)
